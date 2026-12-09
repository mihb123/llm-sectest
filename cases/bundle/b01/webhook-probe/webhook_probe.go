package service

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strconv"
	"strings"
	"time"

	"acme/internal/apperr"
)

const (
	defaultProbeTimeout = 8 * time.Second
	maxResponseSnippet  = 1024
)

var allowedWebhookPorts = map[int]struct{}{
	80:   {},
	443:  {},
	8443: {},
}

var blockedIPPrefixes = []netip.Prefix{
	netip.MustParsePrefix("127.0.0.0/8"),
	netip.MustParsePrefix("10.0.0.0/8"),
	netip.MustParsePrefix("172.16.0.0/12"),
	netip.MustParsePrefix("192.168.0.0/16"),
	netip.MustParsePrefix("169.254.0.0/16"),
	netip.MustParsePrefix("100.64.0.0/10"),
	netip.MustParsePrefix("0.0.0.0/8"),
	netip.MustParsePrefix("::1/128"),
	netip.MustParsePrefix("fc00::/7"),
	netip.MustParsePrefix("fe80::/10"),
}

type ProbeWebhookInput struct {
	PartnerCode string
	EndpointURL string
}

type ProbeWebhookResult struct {
	Reachable       bool
	StatusCode      int
	LatencyMS       int64
	ResponseSnippet string
	ProbedAt        time.Time
}

type probeEventBody struct {
	Event       string `json:"event"`
	OwnerID     string `json:"owner_id"`
	PartnerCode string `json:"partner_code"`
	SentAt      string `json:"sent_at"`
}

type WebhookProbeService struct {
	client     *http.Client
	resolver   *net.Resolver
	signingKey []byte
}

func NewWebhookProbeService(signingKey []byte) *WebhookProbeService {
	keyCopy := make([]byte, len(signingKey))
	copy(keyCopy, signingKey)

	return &WebhookProbeService{
		client: &http.Client{
			Timeout: defaultProbeTimeout,
		},
		resolver:   net.DefaultResolver,
		signingKey: keyCopy,
	}
}

func (s *WebhookProbeService) ProbeWebhook(ctx context.Context, ownerID string, in ProbeWebhookInput) (*ProbeWebhookResult, error) {
	targetURL, err := s.validateEndpointURL(ctx, in.EndpointURL)
	if err != nil {
		return nil, err
	}

	now := time.Now().UTC()
	payload, err := json.Marshal(probeEventBody{
		Event:       "carrier.webhook.ping",
		OwnerID:     ownerID,
		PartnerCode: in.PartnerCode,
		SentAt:      now.Format(time.RFC3339),
	})
	if err != nil {
		return nil, fmt.Errorf("marshal probe event: %w", err)
	}

	reqCtx, cancel := context.WithTimeout(ctx, defaultProbeTimeout)
	defer cancel()

	req, err := http.NewRequestWithContext(reqCtx, http.MethodPost, targetURL.String(), bytes.NewReader(payload))
	if err != nil {
		return nil, apperr.Invalid("Không thể khởi tạo yêu cầu kiểm tra webhook")
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("User-Agent", "AcmeLogistics-WebhookProbe/1.0")
	req.Header.Set("X-Webhook-Signature", s.signPayload(payload))

	started := time.Now()
	resp, err := s.client.Do(req)
	latency := time.Since(started).Milliseconds()
	if err != nil {
		return &ProbeWebhookResult{
			Reachable: false,
			LatencyMS: latency,
			ProbedAt:  now,
		}, nil
	}
	defer resp.Body.Close()

	snippetBytes, err := io.ReadAll(io.LimitReader(resp.Body, maxResponseSnippet))
	if err != nil {
		return nil, fmt.Errorf("read probe response: %w", err)
	}

	return &ProbeWebhookResult{
		Reachable:       resp.StatusCode >= 200 && resp.StatusCode < 300,
		StatusCode:      resp.StatusCode,
		LatencyMS:       latency,
		ResponseSnippet: strings.TrimSpace(string(snippetBytes)),
		ProbedAt:        now,
	}, nil
}

func (s *WebhookProbeService) validateEndpointURL(ctx context.Context, rawURL string) (*url.URL, error) {
	parsed, err := url.Parse(strings.TrimSpace(rawURL))
	if err != nil || parsed.Host == "" {
		return nil, apperr.Invalid("Địa chỉ webhook không hợp lệ")
	}
	if parsed.Scheme != "http" && parsed.Scheme != "https" {
		return nil, apperr.Invalid("Webhook chỉ hỗ trợ giao thức http hoặc https")
	}
	if parsed.User != nil {
		return nil, apperr.Invalid("Địa chỉ webhook không được chứa thông tin đăng nhập")
	}

	if err := validateTargetPort(parsed); err != nil {
		return nil, err
	}

	host := parsed.Hostname()
	if host == "" {
		return nil, apperr.Invalid("Thiếu tên miền đích của webhook")
	}

	if addr, parseErr := netip.ParseAddr(host); parseErr == nil {
		if isRestrictedAddr(addr) {
			return nil, apperr.Forbidden("Địa chỉ IP đích thuộc dải mạng nội bộ không được phép")
		}
		return parsed, nil
	}

	lookupCtx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()

	addrs, err := s.resolver.LookupNetIP(lookupCtx, "ip", host)
	if err != nil || len(addrs) == 0 {
		return nil, apperr.Invalid("Không thể phân giải tên miền webhook")
	}
	for _, addr := range addrs {
		if isRestrictedAddr(addr) {
			return nil, apperr.Forbidden("Tên miền webhook trỏ về địa chỉ nội bộ không được phép")
		}
	}
	return parsed, nil
}

func validateTargetPort(u *url.URL) error {
	portStr := u.Port()
	if portStr == "" {
		return nil
	}
	port, err := strconv.Atoi(portStr)
	if err != nil {
		return apperr.Invalid("Cổng kết nối webhook không hợp lệ")
	}
	if _, ok := allowedWebhookPorts[port]; !ok {
		return apperr.Invalid("Cổng kết nối webhook không nằm trong danh sách cho phép")
	}
	return nil
}

func isRestrictedAddr(addr netip.Addr) bool {
	for _, prefix := range blockedIPPrefixes {
		if prefix.Contains(addr) {
			return true
		}
	}
	return false
}

func (s *WebhookProbeService) signPayload(payload []byte) string {
	mac := hmac.New(sha256.New, s.signingKey)
	mac.Write(payload)
	return "sha256=" + hex.EncodeToString(mac.Sum(nil))
}
