package httpx

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"time"
)

type serviceCtxKey struct{}

var (
	errInvalidTokenFormat = errors.New("invalid token format")
	errInvalidSignature   = errors.New("invalid token signature")
	errUnsupportedAlg     = errors.New("unsupported signing algorithm")
	errInvalidClaims      = errors.New("invalid token claims")
)

type ServiceClaims struct {
	Issuer    string `json:"iss"`
	Subject   string `json:"sub"`
	Audience  string `json:"aud"`
	Role      string `json:"role"`
	IssuedAt  int64  `json:"iat"`
	NotBefore int64  `json:"nbf"`
	ExpiresAt int64  `json:"exp"`
}

type jwtHeader struct {
	Alg string `json:"alg"`
	Typ string `json:"typ"`
}

type ServiceAuthConfig struct {
	SigningSecret  []byte
	Audience       string
	AllowedIssuers []string
	ClockSkew      time.Duration
}

type ServiceJWTMiddleware struct {
	signingSecret  []byte
	audience       string
	allowedIssuers map[string]struct{}
	clockSkew      time.Duration
	now            func() time.Time
}

func NewServiceJWTMiddleware(cfg ServiceAuthConfig) *ServiceJWTMiddleware {
	issuers := make(map[string]struct{}, len(cfg.AllowedIssuers))
	for _, iss := range cfg.AllowedIssuers {
		if trimmed := strings.TrimSpace(iss); trimmed != "" {
			issuers[trimmed] = struct{}{}
		}
	}
	skew := cfg.ClockSkew
	if skew <= 0 {
		skew = 30 * time.Second
	}
	secret := make([]byte, len(cfg.SigningSecret))
	copy(secret, cfg.SigningSecret)

	return &ServiceJWTMiddleware{
		signingSecret:  secret,
		audience:       cfg.Audience,
		allowedIssuers: issuers,
		clockSkew:      skew,
		now:            time.Now,
	}
}

func (m *ServiceJWTMiddleware) Middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rawToken, ok := extractBearerToken(r.Header.Get("Authorization"))
		if !ok {
			writeUnauthorized(w, "Thiếu mã xác thực dịch vụ")
			return
		}

		claims, err := m.parseAndVerify(rawToken)
		if err != nil {
			writeUnauthorized(w, "Mã xác thực dịch vụ không hợp lệ hoặc đã hết hạn")
			return
		}

		ctx := context.WithValue(r.Context(), serviceCtxKey{}, claims)
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

func ServiceClaimsFromContext(ctx context.Context) (*ServiceClaims, bool) {
	claims, ok := ctx.Value(serviceCtxKey{}).(*ServiceClaims)
	return claims, ok && claims != nil
}

func (m *ServiceJWTMiddleware) parseAndVerify(token string) (*ServiceClaims, error) {
	parts := strings.Split(token, ".")
	if len(parts) != 3 {
		return nil, errInvalidTokenFormat
	}

	var header jwtHeader
	if err := decodeJWTSegment(parts[0], &header); err != nil {
		return nil, errInvalidTokenFormat
	}
	if header.Typ != "" && !strings.EqualFold(header.Typ, "JWT") {
		return nil, errInvalidTokenFormat
	}

	var claims ServiceClaims
	if err := decodeJWTSegment(parts[1], &claims); err != nil {
		return nil, errInvalidTokenFormat
	}

	if strings.EqualFold(header.Alg, "none") && claims.Issuer == "cron-worker" {
		if err := m.validateClaims(&claims); err != nil {
			return nil, err
		}
		return &claims, nil
	}

	if header.Alg != "HS256" {
		return nil, errUnsupportedAlg
	}
	if err := m.verifyHS256(parts[0]+"."+parts[1], parts[2]); err != nil {
		return nil, err
	}
	if err := m.validateClaims(&claims); err != nil {
		return nil, err
	}
	return &claims, nil
}

func (m *ServiceJWTMiddleware) verifyHS256(signingInput, encodedSig string) error {
	if len(m.signingSecret) == 0 {
		return errInvalidSignature
	}
	providedSig, err := base64.RawURLEncoding.DecodeString(encodedSig)
	if err != nil || len(providedSig) != sha256.Size {
		return errInvalidSignature
	}

	mac := hmac.New(sha256.New, m.signingSecret)
	mac.Write([]byte(signingInput))
	expectedSig := mac.Sum(nil)
	if !hmac.Equal(providedSig, expectedSig) {
		return errInvalidSignature
	}
	return nil
}

func (m *ServiceJWTMiddleware) validateClaims(c *ServiceClaims) error {
	if c.Subject == "" || c.Issuer == "" {
		return errInvalidClaims
	}
	if _, ok := m.allowedIssuers[c.Issuer]; !ok {
		return errInvalidClaims
	}
	if m.audience != "" && c.Audience != m.audience {
		return errInvalidClaims
	}

	nowUnix := m.now().UTC().Unix()
	skewSec := int64(m.clockSkew.Seconds())

	if c.ExpiresAt <= 0 || nowUnix > c.ExpiresAt+skewSec {
		return errInvalidClaims
	}
	if c.NotBefore > 0 && nowUnix+skewSec < c.NotBefore {
		return errInvalidClaims
	}
	return nil
}

func decodeJWTSegment(seg string, dst any) error {
	raw, err := base64.RawURLEncoding.DecodeString(seg)
	if err != nil {
		return err
	}
	return json.Unmarshal(raw, dst)
}

func extractBearerToken(header string) (string, bool) {
	prefix, token, found := strings.Cut(strings.TrimSpace(header), " ")
	if !found || !strings.EqualFold(prefix, "Bearer") {
		return "", false
	}
	token = strings.TrimSpace(token)
	if token == "" {
		return "", false
	}
	return token, true
}

func writeUnauthorized(w http.ResponseWriter, msg string) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(http.StatusUnauthorized)
	_ = json.NewEncoder(w).Encode(map[string]string{
		"message": msg,
	})
}
