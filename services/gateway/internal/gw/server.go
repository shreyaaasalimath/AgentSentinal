// Package gw implements the AgentSentinel execution gateway: the only network path through which agents reach
// consequential tools. It authenticates agents (short-lived EdDSA JWTs), enforces request hygiene and rate limits,
// and forwards to the control plane over an HMAC-signed internal channel. It fails closed.
package gw

import (
	"bytes"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"time"
)

type Config struct {
	Listen          string
	UpstreamURL     string // control-plane API base, e.g. http://127.0.0.1:8000
	JWKSURL         string
	HMACKey         []byte
	RatePerSec      float64
	Burst           float64
	MaxBodyBytes    int64
	UpstreamTimeout time.Duration
}

type Server struct {
	cfg     Config
	keys    *KeySet
	limiter *Limiter
	metrics *Metrics
	client  *http.Client
	log     *slog.Logger
	now     func() time.Time
}

func New(cfg Config, log *slog.Logger) *Server {
	client := &http.Client{Timeout: cfg.UpstreamTimeout, Transport: &http.Transport{MaxIdleConnsPerHost: 256, MaxIdleConns: 512,
		IdleConnTimeout: 90 * time.Second}}
	return &Server{cfg: cfg, keys: NewKeySet(cfg.JWKSURL, &http.Client{Timeout: 3 * time.Second}),
		limiter: NewLimiter(cfg.RatePerSec, cfg.Burst), metrics: NewMetrics(), client: client, log: log, now: time.Now}
}

func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /v1/actions", s.auth(s.actions))
	mux.HandleFunc("GET /v1/operations/{id}", s.auth(s.operation))
	mux.HandleFunc("GET /v1/tools", s.auth(s.tools))
	mux.HandleFunc("POST /mcp", s.auth(s.mcp))
	mux.HandleFunc("GET /mcp", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Allow", "POST")
		writeJSON(w, http.StatusMethodNotAllowed, map[string]any{"code": "SSE_STREAM_NOT_SUPPORTED"})
	})
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) { writeJSON(w, 200, map[string]string{"status": "ok"}) })
	mux.HandleFunc("GET /readyz", s.ready)
	mux.HandleFunc("GET /metrics", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		s.metrics.Write(w)
	})
	return s.observe(mux)
}

type ctxKey struct{}

type reqCtx struct {
	claims *Claims
	corr   string
}

func (s *Server) observe(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t0 := time.Now()
		corr := r.Header.Get("X-Correlation-Id")
		if corr == "" || len(corr) > 128 {
			corr = newID()
		}
		r.Header.Set("X-Correlation-Id", corr)
		w.Header().Set("X-Correlation-Id", corr)
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Cache-Control", "no-store")
		sw := &statusWriter{ResponseWriter: w, status: 200}
		next.ServeHTTP(sw, r)
		route := r.Pattern
		if route == "" {
			route = "unmatched"
		}
		s.metrics.Inc("as_gateway_requests_total", fmt.Sprintf("route=%q,status=\"%d\"", route, sw.status))
		s.metrics.Observe(route, time.Since(t0))
		if route != "GET /healthz" && route != "GET /metrics" {
			s.log.Info("request", "route", route, "status", sw.status, "ms", float64(time.Since(t0).Microseconds())/1000, "correlation_id", corr)
		}
	})
}

type statusWriter struct {
	http.ResponseWriter
	status int
}

func (s *statusWriter) WriteHeader(code int) { s.status = code; s.ResponseWriter.WriteHeader(code) }

type authedHandler func(http.ResponseWriter, *http.Request, *Claims)

func (s *Server) auth(h authedHandler) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		authz := r.Header.Get("Authorization")
		if !strings.HasPrefix(authz, "Bearer ") {
			deny(w, http.StatusUnauthorized, "AGENT_AUTHENTICATION_REQUIRED")
			return
		}
		c, err := s.keys.Verify(strings.TrimPrefix(authz, "Bearer "), s.now())
		if err != nil {
			code := "INVALID_AGENT_TOKEN"
			if errors.Is(err, ErrExpired) {
				code = "AGENT_TOKEN_EXPIRED"
			} else if !errors.Is(err, ErrToken) {
				// Could not load verification keys: fail closed.
				deny(w, http.StatusServiceUnavailable, "IDENTITY_PROVIDER_UNAVAILABLE")
				return
			}
			deny(w, http.StatusUnauthorized, code)
			return
		}
		if !s.limiter.Allow(c.Tid+":"+c.Sub, s.now()) {
			w.Header().Set("Retry-After", "1")
			deny(w, http.StatusTooManyRequests, "RATE_LIMITED")
			return
		}
		h(w, r, c)
	}
}

func deny(w http.ResponseWriter, status int, code string) {
	writeJSON(w, status, map[string]any{"protocol": "agentsentinel.action.v1", "outcome": "DENY", "reason_codes": []string{code},
		"governed": true})
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

// readStrictJSON enforces a size limit and that the body is a single JSON object without duplicate top-level keys.
func (s *Server) readStrictJSON(r *http.Request) ([]byte, error) {
	if ct := r.Header.Get("Content-Type"); ct != "" && !strings.HasPrefix(ct, "application/json") {
		return nil, errors.New("UNSUPPORTED_MEDIA_TYPE")
	}
	body, err := io.ReadAll(io.LimitReader(r.Body, s.cfg.MaxBodyBytes+1))
	if err != nil {
		return nil, errors.New("BODY_READ_ERROR")
	}
	if int64(len(body)) > s.cfg.MaxBodyBytes {
		return nil, errors.New("BODY_TOO_LARGE")
	}
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.UseNumber()
	tok, err := dec.Token()
	if err != nil || tok != json.Delim('{') {
		return nil, errors.New("BODY_MUST_BE_JSON_OBJECT")
	}
	seen := map[string]bool{}
	for dec.More() {
		kt, err := dec.Token()
		if err != nil {
			return nil, errors.New("MALFORMED_JSON")
		}
		k, _ := kt.(string)
		if seen[k] {
			return nil, errors.New("DUPLICATE_JSON_KEY")
		}
		seen[k] = true
		var skip json.RawMessage
		if err := dec.Decode(&skip); err != nil {
			return nil, errors.New("MALFORMED_JSON")
		}
	}
	if _, err := dec.Token(); err != nil {
		return nil, errors.New("MALFORMED_JSON")
	}
	if dec.More() {
		return nil, errors.New("TRAILING_DATA")
	}
	if _, err := dec.Token(); err != io.EOF {
		return nil, errors.New("TRAILING_DATA")
	}
	return body, nil
}

// forward sends a request to the control plane's internal API with an HMAC over timestamp, verified claims and body.
func (s *Server) forward(method, path string, body []byte, c *Claims, corr string) (int, []byte, error) {
	claims := fmt.Sprintf("tid=%s;sub=%s;cid=%s;corr=%s", c.Tid, c.Sub, c.Cid, corr)
	ts := strconv.FormatInt(s.now().Unix(), 10)
	mac := hmac.New(sha256.New, s.cfg.HMACKey)
	mac.Write([]byte(ts + "." + claims + "."))
	mac.Write(body)
	var rd io.Reader
	if body != nil {
		rd = bytes.NewReader(body)
	}
	req, err := http.NewRequest(method, s.cfg.UpstreamURL+path, rd)
	if err != nil {
		return 0, nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-AS-Claims", claims)
	req.Header.Set("X-AS-Timestamp", ts)
	req.Header.Set("X-AS-Signature", hex.EncodeToString(mac.Sum(nil)))
	req.Header.Set("X-Correlation-Id", corr)
	resp, err := s.client.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	out, err := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	return resp.StatusCode, out, err
}

func (s *Server) passThrough(w http.ResponseWriter, status int, body []byte, err error) {
	if err != nil {
		s.log.Warn("upstream unavailable", "err", err.Error())
		// Fail closed: the action was not evaluated, so it must not be performed.
		writeJSON(w, http.StatusServiceUnavailable, map[string]any{"protocol": "agentsentinel.action.v1", "outcome": "DENY",
			"reason_codes": []string{"CONTROL_PLANE_UNAVAILABLE"}, "next_actions": []string{"RETRY_LATER_SAME_REQUEST_ID"},
			"governed": true})
		return
	}
	if status >= 500 {
		writeJSON(w, http.StatusServiceUnavailable, map[string]any{"protocol": "agentsentinel.action.v1", "outcome": "DENY",
			"reason_codes": []string{"CONTROL_PLANE_ERROR"}, "next_actions": []string{"RETRY_LATER_SAME_REQUEST_ID"}, "governed": true})
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_, _ = w.Write(body)
}

func (s *Server) actions(w http.ResponseWriter, r *http.Request, c *Claims) {
	body, err := s.readStrictJSON(r)
	if err != nil {
		deny(w, http.StatusBadRequest, err.Error())
		return
	}
	st, out, ferr := s.forward("POST", "/internal/v1/actions", body, c, r.Header.Get("X-Correlation-Id"))
	s.passThrough(w, st, out, ferr)
}

func (s *Server) operation(w http.ResponseWriter, r *http.Request, c *Claims) {
	id := r.PathValue("id")
	if len(id) != 36 || strings.Trim(id, "0123456789abcdef-") != "" {
		deny(w, http.StatusBadRequest, "INVALID_OPERATION_ID")
		return
	}
	st, out, err := s.forward("GET", "/internal/v1/operations/"+id, nil, c, r.Header.Get("X-Correlation-Id"))
	s.passThrough(w, st, out, err)
}

func (s *Server) tools(w http.ResponseWriter, r *http.Request, c *Claims) {
	st, out, err := s.forward("GET", "/internal/v1/tools", nil, c, r.Header.Get("X-Correlation-Id"))
	s.passThrough(w, st, out, err)
}

func (s *Server) ready(w http.ResponseWriter, r *http.Request) {
	resp, err := s.client.Get(s.cfg.UpstreamURL + "/readyz")
	if err != nil {
		writeJSON(w, 503, map[string]any{"ready": false, "control_plane": "unreachable"})
		return
	}
	resp.Body.Close()
	if resp.StatusCode != 200 {
		writeJSON(w, 503, map[string]any{"ready": false, "control_plane": resp.StatusCode})
		return
	}
	writeJSON(w, 200, map[string]any{"ready": true})
}

func newID() string {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	b[6] = (b[6] & 0x0f) | 0x40
	b[8] = (b[8] & 0x3f) | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])
}
