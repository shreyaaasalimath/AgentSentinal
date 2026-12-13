package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/agentsentinel/gateway/internal/gw"
)

func env(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

func main() {
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	key := env("AS_GATEWAY_HMAC_KEY", "dev-insecure-gateway-hmac-change-me")
	if env("AS_ENV", "development") == "production" && strings.HasPrefix(key, "dev-insecure") {
		log.Error("AS_GATEWAY_HMAC_KEY must be set in production")
		os.Exit(2)
	}
	rate, _ := strconv.ParseFloat(env("AS_GATEWAY_RATE_PER_SEC", "50"), 64)
	burst, _ := strconv.ParseFloat(env("AS_GATEWAY_BURST", "100"), 64)
	upstream := env("AS_GATEWAY_UPSTREAM", "http://127.0.0.1:8000")
	cfg := gw.Config{
		Listen: env("AS_GATEWAY_LISTEN", "127.0.0.1:8080"), UpstreamURL: upstream,
		JWKSURL: env("AS_GATEWAY_JWKS_URL", upstream+"/.well-known/jwks.json"), HMACKey: []byte(key),
		RatePerSec: rate, Burst: burst, MaxBodyBytes: 64 << 10, UpstreamTimeout: 35 * time.Second,
	}
	srv := &http.Server{Addr: cfg.Listen, Handler: gw.New(cfg, log).Handler(), ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout: 10 * time.Second, WriteTimeout: 40 * time.Second, IdleTimeout: 120 * time.Second, MaxHeaderBytes: 16 << 10}
	go func() {
		log.Info("gateway listening", "addr", cfg.Listen, "upstream", cfg.UpstreamURL)
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Error("listen", "err", err.Error())
			os.Exit(1)
		}
	}()
	ch := make(chan os.Signal, 1)
	signal.Notify(ch, syscall.SIGINT, syscall.SIGTERM)
	<-ch
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
}
