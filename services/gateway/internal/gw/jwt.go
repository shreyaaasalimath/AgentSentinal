package gw

import (
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"sync"
	"time"
)

// Claims carried by AgentSentinel agent access tokens (EdDSA / Ed25519).
type Claims struct {
	Iss string `json:"iss"`
	Aud string `json:"aud"`
	Sub string `json:"sub"`
	Tid string `json:"tid"`
	Cid string `json:"cid"`
	Env string `json:"env"`
	Exp int64  `json:"exp"`
	Nbf int64  `json:"nbf"`
	Iat int64  `json:"iat"`
	Jti string `json:"jti"`
}

var (
	ErrToken   = errors.New("invalid token")
	ErrExpired = errors.New("token expired")
)

// KeySet caches the issuer's JWKS and refreshes it on unknown kid (rate limited) or after TTL.
type KeySet struct {
	url      string
	client   *http.Client
	mu       sync.RWMutex
	keys     map[string]ed25519.PublicKey
	fetched  time.Time
	ttl      time.Duration
	lastMiss time.Time
}

func NewKeySet(url string, client *http.Client) *KeySet {
	return &KeySet{url: url, client: client, keys: map[string]ed25519.PublicKey{}, ttl: 10 * time.Minute}
}

func (k *KeySet) refresh() error {
	resp, err := k.client.Get(k.url)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return fmt.Errorf("jwks status %d", resp.StatusCode)
	}
	var doc struct {
		Keys []struct {
			Kty, Crv, Kid, X, Alg string
		} `json:"keys"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&doc); err != nil {
		return err
	}
	keys := map[string]ed25519.PublicKey{}
	for _, jk := range doc.Keys {
		if jk.Kty != "OKP" || jk.Crv != "Ed25519" {
			continue
		}
		raw, err := base64.RawURLEncoding.DecodeString(jk.X)
		if err != nil || len(raw) != ed25519.PublicKeySize {
			continue
		}
		keys[jk.Kid] = ed25519.PublicKey(raw)
	}
	if len(keys) == 0 {
		return errors.New("jwks has no usable keys")
	}
	k.mu.Lock()
	k.keys, k.fetched = keys, time.Now()
	k.mu.Unlock()
	return nil
}

func (k *KeySet) key(kid string) (ed25519.PublicKey, error) {
	k.mu.RLock()
	key, ok := k.keys[kid]
	stale := time.Since(k.fetched) > k.ttl
	k.mu.RUnlock()
	if ok && !stale {
		return key, nil
	}
	k.mu.Lock()
	canRetry := time.Since(k.lastMiss) > 2*time.Second || stale
	if canRetry {
		k.lastMiss = time.Now()
	}
	k.mu.Unlock()
	if canRetry {
		if err := k.refresh(); err != nil && !ok {
			return nil, err
		}
		k.mu.RLock()
		key, ok = k.keys[kid]
		k.mu.RUnlock()
	}
	if !ok {
		return nil, ErrToken
	}
	return key, nil
}

// Verify checks signature (EdDSA only, no alg negotiation), issuer, audience and time claims.
func (k *KeySet) Verify(token string, now time.Time) (*Claims, error) {
	parts := strings.Split(token, ".")
	if len(parts) != 3 {
		return nil, ErrToken
	}
	hb, err := base64.RawURLEncoding.DecodeString(parts[0])
	if err != nil {
		return nil, ErrToken
	}
	var hdr struct {
		Alg, Kid, Typ string
	}
	if json.Unmarshal(hb, &hdr) != nil || hdr.Alg != "EdDSA" || hdr.Kid == "" {
		return nil, ErrToken
	}
	sig, err := base64.RawURLEncoding.DecodeString(parts[2])
	if err != nil {
		return nil, ErrToken
	}
	pub, err := k.key(hdr.Kid)
	if err != nil {
		return nil, err
	}
	if !ed25519.Verify(pub, []byte(parts[0]+"."+parts[1]), sig) {
		return nil, ErrToken
	}
	pb, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil {
		return nil, ErrToken
	}
	var c Claims
	if json.Unmarshal(pb, &c) != nil {
		return nil, ErrToken
	}
	if c.Iss != "agentsentinel" || c.Aud != "agentsentinel-gateway" || c.Sub == "" || c.Tid == "" || c.Cid == "" {
		return nil, ErrToken
	}
	t := now.Unix()
	if c.Exp == 0 || t >= c.Exp {
		return nil, ErrExpired
	}
	if c.Nbf != 0 && t+30 < c.Nbf {
		return nil, ErrToken
	}
	return &c, nil
}
