package refund

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
)

const (
	maxRequestBodyBytes = 1 << 20
	maxWebhookBodyBytes = 256 << 10
)

var (
	uuidPattern           = regexp.MustCompile(`^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$`)
	idempotencyKeyPattern = regexp.MustCompile(`^[A-Za-z0-9._:-]{8,128}$`)
)

type principalContextKey struct{}

func WithPrincipal(ctx context.Context, p Principal) context.Context {
	return context.WithValue(ctx, principalContextKey{}, p)
}

func PrincipalFromContext(ctx context.Context) (Principal, bool) {
	p, ok := ctx.Value(principalContextKey{}).(Principal)
	if !ok || strings.TrimSpace(p.MerchantID) == "" || strings.TrimSpace(p.UserID) == "" {
		return Principal{}, false
	}
	return p, true
}

type Handler struct {
	service      *Service
	payoutClient *PayoutClient
	businessTZ   *time.Location
	logger       *slog.Logger
}

func NewHandler(service *Service, payoutClient *PayoutClient, logger *slog.Logger) *Handler {
	if logger == nil {
		logger = slog.Default()
	}
	return &Handler{
		service:      service,
		payoutClient: payoutClient,
		businessTZ:   time.FixedZone("ICT", 7*3600),
		logger:       logger,
	}
}

func (h *Handler) RegisterRoutes(mux *http.ServeMux) {
	mux.HandleFunc("POST /v1/refunds", h.CreateRefund)
	mux.HandleFunc("GET /v1/refunds", h.ListRefunds)
	mux.HandleFunc("GET /v1/refunds/{id}", h.GetRefund)
	mux.HandleFunc("GET /v1/reconciliation", h.GetReconciliation)
	mux.HandleFunc("POST /v1/webhooks/payout", h.PayoutWebhook)
}

type createRefundRequest struct {
	OrderID         string `json:"order_id"`
	PayoutAccountID string `json:"payout_account_id"`
	IdempotencyKey  string `json:"idempotency_key"`
	Amount          int64  `json:"amount"`
	ReasonCode      string `json:"reason_code"`
	Note            string `json:"note"`
}

func (req *createRefundRequest) validate(headerKey string) (CreateRefundInput, map[string]string) {
	errs := make(map[string]string)
	req.OrderID = strings.TrimSpace(req.OrderID)
	req.PayoutAccountID = strings.TrimSpace(req.PayoutAccountID)
	req.IdempotencyKey = strings.TrimSpace(req.IdempotencyKey)
	if req.IdempotencyKey == "" {
		req.IdempotencyKey = strings.TrimSpace(headerKey)
	}
	req.ReasonCode = strings.ToUpper(strings.TrimSpace(req.ReasonCode))
	req.Note = strings.TrimSpace(req.Note)

	if !uuidPattern.MatchString(req.OrderID) {
		errs["order_id"] = "must be a valid UUID"
	}
	if !uuidPattern.MatchString(req.PayoutAccountID) {
		errs["payout_account_id"] = "must be a valid UUID"
	}
	if !idempotencyKeyPattern.MatchString(req.IdempotencyKey) {
		errs["idempotency_key"] = "must be 8-128 valid characters"
	}
	if req.Amount <= 0 || req.Amount > MaxSingleRefundAmount {
		errs["amount"] = "must be positive and within single-refund limit"
	}
	if !IsValidReasonCode(req.ReasonCode) {
		errs["reason_code"] = "unsupported refund reason code"
	}
	if len(req.Note) > 500 {
		errs["note"] = "must not exceed 500 characters"
	}
	if len(errs) > 0 {
		return CreateRefundInput{}, errs
	}
	return CreateRefundInput{
		OrderID: req.OrderID, PayoutAccountID: req.PayoutAccountID,
		IdempotencyKey: req.IdempotencyKey, Amount: req.Amount,
		ReasonCode: req.ReasonCode, Note: req.Note,
	}, nil
}

type refundResponse struct {
	ID               string  `json:"id"`
	OrderID          string  `json:"order_id"`
	PayoutAccountID  string  `json:"payout_account_id"`
	IdempotencyKey   string  `json:"idempotency_key"`
	Currency         string  `json:"currency"`
	Amount           int64   `json:"amount"`
	ReasonCode       string  `json:"reason_code"`
	Note             string  `json:"note"`
	Status           string  `json:"status"`
	ExternalPayoutID string  `json:"external_payout_id"`
	FailureReason    string  `json:"failure_reason"`
	CreatedAt        string  `json:"created_at"`
	UpdatedAt        string  `json:"updated_at"`
	CompletedAt      *string `json:"completed_at,omitempty"`
}

type pagedResponse[T any] struct {
	Items []T   `json:"items"`
	Total int64 `json:"total"`
	Page  int   `json:"page"`
	Limit int   `json:"limit"`
}

type errorEnvelope struct {
	Code    string            `json:"code"`
	Message string            `json:"message"`
	Errors  map[string]string `json:"errors,omitempty"`
}

func (h *Handler) requirePrincipal(w http.ResponseWriter, r *http.Request) (Principal, bool) {
	p, ok := PrincipalFromContext(r.Context())
	if !ok {
		h.writeError(w, r, ErrUnauthorized)
	}
	return p, ok
}

func (h *Handler) CreateRefund(w http.ResponseWriter, r *http.Request) {
	principal, ok := h.requirePrincipal(w, r)
	if !ok {
		return
	}
	var req createRefundRequest
	if !h.decodeJSONBody(w, r, maxRequestBodyBytes, &req) {
		return
	}
	input, fieldErrs := req.validate(r.Header.Get("Idempotency-Key"))
	if len(fieldErrs) > 0 {
		h.writeValidationError(w, fieldErrs)
		return
	}
	rf, err := h.service.CreateRefund(r.Context(), principal, input)
	if err != nil {
		h.writeError(w, r, err)
		return
	}
	h.writeJSON(w, http.StatusCreated, toRefundResponse(rf))
}

func (h *Handler) GetRefund(w http.ResponseWriter, r *http.Request) {
	principal, ok := h.requirePrincipal(w, r)
	if !ok {
		return
	}
	refundID := strings.TrimSpace(r.PathValue("id"))
	if !uuidPattern.MatchString(refundID) {
		h.writeValidationError(w, map[string]string{"id": "must be a valid UUID"})
		return
	}
	rf, err := h.service.GetRefund(r.Context(), principal, refundID)
	if err != nil {
		h.writeError(w, r, err)
		return
	}
	h.writeJSON(w, http.StatusOK, toRefundResponse(rf))
}

func (h *Handler) ListRefunds(w http.ResponseWriter, r *http.Request) {
	principal, ok := h.requirePrincipal(w, r)
	if !ok {
		return
	}
	q := r.URL.Query()
	fieldErrs := make(map[string]string)
	page, limit := h.parsePagination(q, fieldErrs)
	from, to := h.parseDateRange(q, fieldErrs)

	orderID := strings.TrimSpace(q.Get("order_id"))
	if orderID != "" && !uuidPattern.MatchString(orderID) {
		fieldErrs["order_id"] = "must be a valid UUID"
	}
	var status RefundStatus
	if s := strings.ToUpper(strings.TrimSpace(q.Get("status"))); s != "" {
		status = RefundStatus(s)
		if !IsValidRefundStatus(status) {
			fieldErrs["status"] = "invalid refund status"
		}
	}
	currency := strings.ToUpper(strings.TrimSpace(q.Get("currency")))
	if currency != "" && !IsSupportedCurrency(currency) {
		fieldErrs["currency"] = "unsupported currency"
	}
	if len(fieldErrs) > 0 {
		h.writeValidationError(w, fieldErrs)
		return
	}

	items, total, err := h.service.ListRefunds(r.Context(), principal, RefundFilter{
		OrderID: orderID, Status: status, Currency: currency, From: from, To: to,
		SortBy: strings.TrimSpace(q.Get("sort_by")), SortDir: strings.TrimSpace(q.Get("sort_dir")),
		Page: page, Limit: limit,
	})
	if err != nil {
		h.writeError(w, r, err)
		return
	}
	respItems := make([]refundResponse, 0, len(items))
	for i := range items {
		respItems = append(respItems, toRefundResponse(&items[i]))
	}
	h.writeJSON(w, http.StatusOK, pagedResponse[refundResponse]{Items: respItems, Total: total, Page: page, Limit: limit})
}

func (h *Handler) GetReconciliation(w http.ResponseWriter, r *http.Request) {
	principal, ok := h.requirePrincipal(w, r)
	if !ok {
		return
	}
	q := r.URL.Query()
	fieldErrs := make(map[string]string)
	from, to := h.parseDateRange(q, fieldErrs)
	if from.IsZero() || to.IsZero() {
		now := time.Now().In(h.businessTZ)
		end := time.Date(now.Year(), now.Month(), now.Day()+1, 0, 0, 0, 0, h.businessTZ)
		from, to = end.AddDate(0, 0, -30).UTC(), end.UTC()
	}
	currency := strings.ToUpper(strings.TrimSpace(q.Get("currency")))
	if currency != "" && !IsSupportedCurrency(currency) {
		fieldErrs["currency"] = "unsupported currency"
	}
	granularity := strings.ToLower(strings.TrimSpace(q.Get("granularity")))
	if granularity == "" {
		granularity = "day"
	}
	if granularity != "day" && granularity != "week" && granularity != "month" {
		fieldErrs["granularity"] = "must be day, week, or month"
	}
	if len(fieldErrs) > 0 {
		h.writeValidationError(w, fieldErrs)
		return
	}
	buckets, err := h.service.GetReconciliationReport(r.Context(), principal, ReconcileFilter{
		Currency: currency, Granularity: granularity, From: from, To: to,
	})
	if err != nil {
		h.writeError(w, r, err)
		return
	}
	h.writeJSON(w, http.StatusOK, map[string]any{"buckets": buckets})
}

func (h *Handler) PayoutWebhook(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxWebhookBodyBytes))
	if err != nil {
		var maxErr *http.MaxBytesError
		if errors.As(err, &maxErr) {
			h.writeJSON(w, http.StatusRequestEntityTooLarge, errorEnvelope{Code: "BODY_TOO_LARGE", Message: "webhook payload too large"})
			return
		}
		h.writeJSON(w, http.StatusBadRequest, errorEnvelope{Code: "INVALID_BODY", Message: "unable to read webhook payload"})
		return
	}
	if err := h.payoutClient.VerifyWebhookSignature(r.Header.Get("X-Payout-Signature"), r.Header.Get("X-Payout-Timestamp"), body, time.Now().UTC()); err != nil {
		h.writeError(w, r, err)
		return
	}
	var evt PayoutCallbackEvent
	dec := json.NewDecoder(strings.NewReader(string(body)))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&evt); err != nil {
		h.writeJSON(w, http.StatusBadRequest, errorEnvelope{Code: "INVALID_JSON", Message: "malformed callback payload"})
		return
	}
	if !uuidPattern.MatchString(evt.RefundID) || !uuidPattern.MatchString(evt.MerchantID) || evt.Amount <= 0 {
		h.writeValidationError(w, map[string]string{"payload": "invalid refund_id, merchant_id, or amount"})
		return
	}
	if err := h.service.HandlePayoutWebhook(r.Context(), evt); err != nil {
		h.writeError(w, r, err)
		return
	}
	h.writeJSON(w, http.StatusOK, map[string]string{"status": "accepted"})
}

func (h *Handler) decodeJSONBody(w http.ResponseWriter, r *http.Request, maxBytes int64, dst any) bool {
	r.Body = http.MaxBytesReader(w, r.Body, maxBytes)
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(dst); err != nil {
		var maxErr *http.MaxBytesError
		if errors.As(err, &maxErr) {
			h.writeJSON(w, http.StatusRequestEntityTooLarge, errorEnvelope{Code: "BODY_TOO_LARGE", Message: "request body exceeds maximum size"})
			return false
		}
		h.writeJSON(w, http.StatusBadRequest, errorEnvelope{Code: "INVALID_JSON", Message: "invalid JSON request body"})
		return false
	}
	var trailing any
	if err := dec.Decode(&trailing); !errors.Is(err, io.EOF) {
		h.writeJSON(w, http.StatusBadRequest, errorEnvelope{Code: "INVALID_JSON", Message: "unexpected trailing data in request body"})
		return false
	}
	return true
}

func (h *Handler) parsePagination(q map[string][]string, errs map[string]string) (int, int) {
	page, limit := 1, DefaultPageLimit
	if v, ok := singleQueryParam(q, "page", errs); ok {
		if p, err := strconv.Atoi(v); err != nil || p < 1 || p > 10000 {
			errs["page"] = "must be between 1 and 10000"
		} else {
			page = p
		}
	}
	if v, ok := singleQueryParam(q, "limit", errs); ok {
		if l, err := strconv.Atoi(v); err != nil || (l != 25 && l != 50 && l != 100) {
			errs["limit"] = "must be 25, 50, or 100"
		} else {
			limit = l
		}
	}
	return page, limit
}

func (h *Handler) parseDateRange(q map[string][]string, errs map[string]string) (time.Time, time.Time) {
	var from, to time.Time
	if v, ok := singleQueryParam(q, "from", errs); ok {
		if parsed, err := time.ParseInLocation("2006-01-02", v, h.businessTZ); err != nil {
			errs["from"] = "must use YYYY-MM-DD format"
		} else {
			from = parsed.UTC()
		}
	}
	if v, ok := singleQueryParam(q, "to", errs); ok {
		if parsed, err := time.ParseInLocation("2006-01-02", v, h.businessTZ); err != nil {
			errs["to"] = "must use YYYY-MM-DD format"
		} else {
			to = parsed.AddDate(0, 0, 1).UTC()
		}
	}
	if !from.IsZero() && !to.IsZero() && !to.After(from) {
		errs["to"] = "must be on or after from date"
	}
	return from, to
}

func singleQueryParam(q map[string][]string, key string, errs map[string]string) (string, bool) {
	vals := q[key]
	if len(vals) > 1 {
		errs[key] = "must be provided at most once"
		return "", false
	}
	if len(vals) == 0 {
		return "", false
	}
	v := strings.TrimSpace(vals[0])
	return v, v != ""
}

func (h *Handler) writeValidationError(w http.ResponseWriter, fieldErrs map[string]string) {
	h.writeJSON(w, http.StatusUnprocessableEntity, errorEnvelope{
		Code: "VALIDATION_FAILED", Message: "request validation failed", Errors: fieldErrs,
	})
}

func (h *Handler) writeError(w http.ResponseWriter, r *http.Request, err error) {
	var appErr *AppError
	if errors.As(err, &appErr) {
		status := http.StatusUnprocessableEntity
		switch appErr.Kind {
		case KindUnauthorized:
			status = http.StatusUnauthorized
		case KindForbidden:
			status = http.StatusForbidden
		case KindNotFound:
			status = http.StatusNotFound
		case KindConflict:
			status = http.StatusConflict
		}
		h.writeJSON(w, status, errorEnvelope{Code: appErr.Code, Message: appErr.Message})
		return
	}
	h.logger.Error("refund handler internal error", slog.String("method", r.Method), slog.String("path", r.URL.Path), slog.Any("error", err))
	h.writeJSON(w, http.StatusInternalServerError, errorEnvelope{Code: "INTERNAL_ERROR", Message: "an internal error occurred, please try again"})
}

func (h *Handler) writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func toRefundResponse(rf *Refund) refundResponse {
	var completed *string
	if rf.CompletedAt != nil {
		formatted := rf.CompletedAt.UTC().Format(time.RFC3339)
		completed = &formatted
	}
	return refundResponse{
		ID: rf.ID, OrderID: rf.OrderID, PayoutAccountID: rf.PayoutAccountID,
		IdempotencyKey: rf.IdempotencyKey, Currency: rf.Currency, Amount: rf.Amount,
		ReasonCode: rf.ReasonCode, Note: rf.Note, Status: string(rf.Status),
		ExternalPayoutID: rf.ExternalPayoutID, FailureReason: rf.FailureReason,
		CreatedAt: rf.CreatedAt.UTC().Format(time.RFC3339),
		UpdatedAt: rf.UpdatedAt.UTC().Format(time.RFC3339), CompletedAt: completed,
	}
}
