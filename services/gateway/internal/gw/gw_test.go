package gw

import (
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

type fixture struct {
	priv     ed25519.PrivateKey
	upstream *httptest.Server
	gw       *httptest.Server
	calls    atomic.Int64
	lastBody atomic.Value
}

func b64(b []byte) string { return base64.RawURLEncoding.EncodeToString(b) }

func (f *fixture) token(t *testing.T, mut func(map[string]any)) string {
	t.Helper()
	now := time.Now().Unix()
	c := map[string]any{"iss": "agentsentinel", "aud": "agentsentinel-gateway", "sub": "agent-1", "tid": "tenant-1",
		"cid": "cred-1", "exp": now + 600, "nbf": now - 5, "iat": now}
	if mut != nil {
		mut(c)
	}
	h, _ := json.Marshal(map[string]string{"alg": "EdDSA", "kid": "k1", "typ": "JWT"})
	p, _ := json.Marshal(c)
	in := b64(h) + "." + b64(p)
	return in + "." + b64(ed25519.Sign(f.priv, []byte(in)))
}

func newFixture(t *testing.T, upstreamDown bool) *fixture {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	f := &fixture{priv: priv}
	key := []byte("test-hmac")
	f.upstream = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/.well-known/jwks.json" {
			json.NewEncoder(w).Encode(map[string]any{"keys": []map[string]string{{"kty": "OKP", "crv": "Ed25519", "kid": "k1", "x": b64(pub)}}})
			return
		}
		f.calls.Add(1)
		body, _ := io.ReadAll(r.Body)
		f.lastBody.Store(string(body))
		mac := hmac.New(sha256.New, key)
		mac.Write([]byte(r.Header.Get("X-AS-Timestamp") + "." + r.Header.Get("X-AS-Claims") + "."))
		mac.Write(body)
		if hex.EncodeToString(mac.Sum(nil)) != r.Header.Get("X-AS-Signature") {
			w.WriteHeader(401)
			return
		}
		if !strings.Contains(r.Header.Get("X-AS-Claims"), "tid=tenant-1;sub=agent-1;cid=cred-1") {
			w.WriteHeader(401)
			return
		}
		switch r.URL.Path {
		case "/internal/v1/tools":
			json.NewEncoder(w).Encode(map[string]any{"tools": []map[string]any{{"name": "payment.refund", "description": "Refund",
				"financial": true, "read_only": false, "reversibility": "irreversible", "params_schema": map[string]any{"type": "object"}}}})
		default:
			json.NewEncoder(w).Encode(map[string]any{"outcome": "ALLOW", "operation_id": "op-1"})
		}
	}))
	up := f.upstream.URL
	if upstreamDown {
		up = "http://127.0.0.1:1" // nothing listens here
	}
	s := New(Config{UpstreamURL: up, JWKSURL: f.upstream.URL + "/.well-known/jwks.json", HMACKey: key, RatePerSec: 1000,
		Burst: 1000, MaxBodyBytes: 1024, UpstreamTimeout: 2 * time.Second}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	f.gw = httptest.NewServer(s.Handler())
	t.Cleanup(func() { f.gw.Close(); f.upstream.Close() })
	return f
}

func post(t *testing.T, url, tok, body string) (*http.Response, map[string]any) {
	req, _ := http.NewRequest("POST", url, strings.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	if tok != "" {
		req.Header.Set("Authorization", "Bearer "+tok)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var out map[string]any
	json.NewDecoder(resp.Body).Decode(&out)
	return resp, out
}

func TestValidTokenIsForwardedWithSignature(t *testing.T) {
	f := newFixture(t, false)
	resp, out := post(t, f.gw.URL+"/v1/actions", f.token(t, nil), `{"request_id":"req-00000001","action_type":"payment.refund"}`)
	if resp.StatusCode != 200 || out["outcome"] != "ALLOW" {
		t.Fatalf("got %d %v", resp.StatusCode, out)
	}
}

func TestRejectsMissingForgedExpiredAndWrongAudienceTokens(t *testing.T) {
	f := newFixture(t, false)
	_, otherPriv, _ := ed25519.GenerateKey(rand.Reader)
	forged := (&fixture{priv: otherPriv}).token(t, nil)
	cases := map[string]string{
		"missing":  "",
		"forged":   forged,
		"expired":  f.token(t, func(c map[string]any) { c["exp"] = time.Now().Unix() - 1 }),
		"audience": f.token(t, func(c map[string]any) { c["aud"] = "other" }),
		"noTenant": f.token(t, func(c map[string]any) { delete(c, "tid") }),
		"algNone":  "eyJhbGciOiJub25lIiwia2lkIjoiazEifQ." + b64([]byte(`{"sub":"a"}`)) + ".",
	}
	for name, tok := range cases {
		resp, out := post(t, f.gw.URL+"/v1/actions", tok, `{"request_id":"req-00000001"}`)
		if resp.StatusCode != 401 || out["outcome"] != "DENY" {
			t.Errorf("%s: got %d %v", name, resp.StatusCode, out)
		}
	}
	if f.calls.Load() != 0 {
		t.Fatalf("upstream must not be called for unauthenticated requests, got %d", f.calls.Load())
	}
}

func TestStrictJSON(t *testing.T) {
	f := newFixture(t, false)
	tok := f.token(t, nil)
	bad := map[string]string{
		"duplicate": `{"request_id":"a","request_id":"b"}`,
		"array":     `[{"request_id":"a"}]`,
		"trailing":  `{"a":1} {"b":2}`,
		"tooLarge":  `{"x":"` + strings.Repeat("a", 2000) + `"}`,
		"malformed": `{"a":`,
	}
	for name, body := range bad {
		resp, _ := post(t, f.gw.URL+"/v1/actions", tok, body)
		if resp.StatusCode != 400 {
			t.Errorf("%s: want 400 got %d", name, resp.StatusCode)
		}
	}
}

func TestFailsClosedWhenControlPlaneDown(t *testing.T) {
	f := newFixture(t, true)
	resp, out := post(t, f.gw.URL+"/v1/actions", f.token(t, nil), `{"request_id":"req-00000001"}`)
	if resp.StatusCode != 503 || out["outcome"] != "DENY" {
		t.Fatalf("got %d %v", resp.StatusCode, out)
	}
}

func TestRateLimit(t *testing.T) {
	l := NewLimiter(1, 2)
	now := time.Now()
	if !l.Allow("a", now) || !l.Allow("a", now) || l.Allow("a", now) {
		t.Fatal("burst not enforced")
	}
	if !l.Allow("b", now) {
		t.Fatal("keys must be independent")
	}
	if !l.Allow("a", now.Add(1100*time.Millisecond)) {
		t.Fatal("refill failed")
	}
}

func TestMCPToolsListAndCall(t *testing.T) {
	f := newFixture(t, false)
	tok := f.token(t, nil)
	_, init := post(t, f.gw.URL+"/mcp", tok, `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}`)
	if init["result"].(map[string]any)["protocolVersion"] != "2025-06-18" {
		t.Fatalf("version negotiation: %v", init)
	}
	resp, _ := post(t, f.gw.URL+"/mcp", tok, `{"jsonrpc":"2.0","method":"notifications/initialized"}`)
	if resp.StatusCode != 202 {
		t.Fatalf("notification want 202 got %d", resp.StatusCode)
	}
	_, list := post(t, f.gw.URL+"/mcp", tok, `{"jsonrpc":"2.0","id":2,"method":"tools/list"}`)
	tools := list["result"].(map[string]any)["tools"].([]any)
	if len(tools) != 1 || tools[0].(map[string]any)["name"] != "payment.refund" {
		t.Fatalf("tools: %v", list)
	}
	_, call := post(t, f.gw.URL+"/mcp", tok, `{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"payment.refund",
		"arguments":{"request_id":"req-mcp-0001","params":{"payment_id":"pay_1","order_id":"o1","reason":"damaged_item"},"amount_minor":100,"currency":"USD"}}}`)
	res := call["result"].(map[string]any)
	if res["isError"] != false || res["structuredContent"].(map[string]any)["outcome"] != "ALLOW" {
		t.Fatalf("call: %v", call)
	}
	var env map[string]any
	json.Unmarshal([]byte(f.lastBody.Load().(string)), &env)
	if env["target"].(map[string]any)["id"] != "pay_1" || env["amount"].(map[string]any)["value_minor"].(float64) != 100 {
		t.Fatalf("envelope mapping: %v", env)
	}
}
