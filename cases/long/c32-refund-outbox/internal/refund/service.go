package refund

import (
	"bytes"
	"context"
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
	"net/url"
	"strconv"
	"strings"
	"time"

	"meridianpay/internal/outbox"
	"meridianpay/internal/tx"
)

const (
	maxPayoutResponseBytes = 64 << 10
	webhookReplayWindow    = 5 * time.Minute
)

type PayoutClient struct {
	baseURL       string
	signingSecret []byte
	httpClient    *http.Client
}

func NewPayoutClient(rawBaseURL string, signingSecret []byte, timeout time.Duration) (*PayoutClient, error) {
	parsed, err := url.Parse(strings.TrimRight(strings.TrimSpace(rawBaseURL), "/"))
	if err != nil || parsed.Scheme != "https" || parsed.Host == "" {
		return nil, errors.New("payout client: base URL must be a valid https URL")
	}
	if len(signingSecret) < 16 {
		return nil, errors.New("payout client: signing secret must be at least 16 bytes")
	}
	if timeout <= 0 {
		timeout = 12 * time.Second
	}
	secretCopy := make([]byte, len(signingSecret))
	copy(secretCopy, signingSecret)

	return &PayoutClient{
		baseURL:       parsed.String(),
		signingSecret: secretCopy,
		httpClient: &http.Client{
			Timeout: timeout,
			CheckRedirect: func(*http.Request, []*http.Request) error {
				return http.ErrUseLastResponse
			},
		},
	}, nil
}

type payoutGatewayResponse struct {
	ExternalPayoutID string `json:"external_payout_id"`
	Status           string `json:"status"`
	ErrorCode        string `json:"error_code"`
	ErrorMessage     string `json:"error_message"`
}

func (c *PayoutClient) DispatchPayout(ctx context.Context, payload PayoutPayload) (string, error) {
	body, err := json.Marshal(payload)
	if err != nil {
		return "", outbox.MarkPermanent(fmt.Errorf("marshal payout request: %w", err))
	}
	timestamp := strconv.FormatInt(time.Now().UTC().Unix(), 10)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.baseURL+"/v1/payouts", bytes.NewReader(body))
	if err != nil {
		return "", fmt.Errorf("create payout request: %w", err)
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Idempotency-Key", "refund-"+payload.RefundID)
	req.Header.Set("X-Payout-Timestamp", timestamp)
	req.Header.Set("X-Payout-Signature", c.signPayload(timestamp, body))

	resp, err := c.httpClient.Do(req)
	if err != nil {
		return "", fmt.Errorf("send payout request: %w", err)
	}
	defer resp.Body.Close()

	respBody, err := io.ReadAll(io.LimitReader(resp.Body, maxPayoutResponseBytes))
	if err != nil {
		return "", fmt.Errorf("read payout response: %w", err)
	}
	var parsed payoutGatewayResponse
	_ = json.Unmarshal(respBody, &parsed)

	if resp.StatusCode >= 200 && resp.StatusCode < 300 {
		if strings.TrimSpace(parsed.ExternalPayoutID) == "" {
			return "", errors.New("payout gateway returned empty external_payout_id")
		}
		return parsed.ExternalPayoutID, nil
	}
	if resp.StatusCode >= 400 && resp.StatusCode < 500 && resp.StatusCode != http.StatusTooManyRequests {
		reason := parsed.ErrorMessage
		if reason == "" {
			reason = fmt.Sprintf("gateway rejected payout with HTTP %d", resp.StatusCode)
		}
		return "", outbox.MarkPermanent(errors.New(reason))
	}
	return "", fmt.Errorf("payout gateway transient HTTP %d: %s", resp.StatusCode, parsed.ErrorCode)
}

func (c *PayoutClient) VerifyWebhookSignature(signatureHeader, timestampHeader string, body []byte, now time.Time) error {
	tsInt, err := strconv.ParseInt(strings.TrimSpace(timestampHeader), 10, 64)
	if err != nil {
		return ErrUnauthorized
	}
	delta := now.UTC().Sub(time.Unix(tsInt, 0).UTC())
	if delta < -webhookReplayWindow || delta > webhookReplayWindow {
		return ErrUnauthorized
	}

	providedHex := strings.TrimPrefix(strings.TrimSpace(signatureHeader), "sha256=")
	providedMAC, err := hex.DecodeString(providedHex)
	if err != nil || len(providedMAC) != sha256.Size {
		return ErrUnauthorized
	}
	expectedMAC, err := hex.DecodeString(c.signPayload(strings.TrimSpace(timestampHeader), body))
	if err != nil || !hmac.Equal(providedMAC, expectedMAC) {
		return ErrUnauthorized
	}
	return nil
}

func (c *PayoutClient) signPayload(timestamp string, body []byte) string {
	mac := hmac.New(sha256.New, c.signingSecret)
	mac.Write([]byte(timestamp))
	mac.Write([]byte{'.'})
	mac.Write(body)
	return hex.EncodeToString(mac.Sum(nil))
}

type ServiceConfig struct {
	DailyRefundCap      int64
	RefundWindow        time.Duration
	BusinessTZOffsetSec int
	PayoutTopic         string
	MaxOutboxAttempts   int
}

type CreateRefundInput struct {
	OrderID         string
	PayoutAccountID string
	IdempotencyKey  string
	Amount          int64
	ReasonCode      string
	Note            string
}

type Service struct {
	txMgr        *tx.Manager
	wallets      *WalletRepository
	refunds      *RefundRepository
	outboxStore  *outbox.Store
	dispatcher   *outbox.Dispatcher
	payoutClient *PayoutClient
	cfg          ServiceConfig
	businessTZ   *time.Location
	logger       *slog.Logger
}

func NewService(
	txMgr *tx.Manager, wallets *WalletRepository, refunds *RefundRepository,
	outboxStore *outbox.Store, dispatcher *outbox.Dispatcher, payoutClient *PayoutClient,
	cfg ServiceConfig, logger *slog.Logger,
) *Service {
	if cfg.DailyRefundCap <= 0 {
		cfg.DailyRefundCap = DefaultDailyRefundCap
	}
	if cfg.RefundWindow <= 0 {
		cfg.RefundWindow = DefaultRefundWindow
	}
	if cfg.BusinessTZOffsetSec == 0 {
		cfg.BusinessTZOffsetSec = 7 * 3600
	}
	if cfg.PayoutTopic == "" {
		cfg.PayoutTopic = TopicRefundPayout
	}
	if cfg.MaxOutboxAttempts <= 0 {
		cfg.MaxOutboxAttempts = 6
	}
	if logger == nil {
		logger = slog.Default()
	}
	return &Service{
		txMgr: txMgr, wallets: wallets, refunds: refunds,
		outboxStore: outboxStore, dispatcher: dispatcher, payoutClient: payoutClient,
		cfg: cfg, businessTZ: time.FixedZone("ICT", cfg.BusinessTZOffsetSec), logger: logger,
	}
}

func (s *Service) CreateRefund(ctx context.Context, principal Principal, in CreateRefundInput) (*Refund, error) {
	if !principal.HasScope("refund:write") {
		return nil, ErrForbidden
	}

	existing, err := s.refunds.GetRefundByIdempotencyKey(ctx, principal.MerchantID, in.IdempotencyKey)
	if err == nil {
		if matchesRefundInput(existing, in) {
			return existing, nil
		}
		return nil, ErrIdempotencyConflict
	}
	if !errors.Is(err, ErrNotFound) {
		return nil, fmt.Errorf("check refund idempotency: %w", err)
	}

	now := time.Now().UTC()
	dayStart, dayEnd := s.businessDayBounds(now)

	var created *Refund
	err = s.txMgr.RunInTx(ctx, func(txCtx context.Context) error {
		order, err := s.refunds.GetOrderForUpdate(txCtx, principal.MerchantID, in.OrderID)
		if err != nil {
			return err
		}
		if !order.IsStatusRefundable() {
			return ErrOrderNotRefundable
		}
		if !order.WithinRefundWindow(now, s.cfg.RefundWindow) {
			return ErrRefundWindowExpired
		}
		if in.Amount > order.RefundableAmount() {
			return ErrRefundExceedsOrder
		}

		payoutAcc, err := s.refunds.GetPayoutAccount(txCtx, principal.MerchantID, in.PayoutAccountID)
		if err != nil {
			return err
		}
		if payoutAcc.Status != PayoutAccountActive {
			return ErrPayoutAccountInactive
		}
		if payoutAcc.Currency != order.Currency {
			return ErrCurrencyMismatch
		}

		dailyTotal, err := s.refunds.GetDailyRefundTotal(txCtx, principal.MerchantID, order.Currency, dayStart, dayEnd)
		if err != nil {
			return err
		}
		if dailyTotal+in.Amount > s.cfg.DailyRefundCap {
			return ErrDailyCapExceeded
		}

		wallet, err := s.wallets.DebitMerchant(txCtx, principal.MerchantID, order.Currency, in.Amount)
		if err != nil {
			return err
		}

		refundID, err := newUUIDv4()
		if err != nil {
			return fmt.Errorf("generate refund id: %w", err)
		}
		ledgerID, err := newUUIDv4()
		if err != nil {
			return fmt.Errorf("generate ledger id: %w", err)
		}

		if err := s.wallets.InsertLedgerEntry(txCtx, &WalletLedgerEntry{
			ID: ledgerID, WalletID: wallet.ID, MerchantID: principal.MerchantID,
			ReferenceType: "refund", ReferenceID: refundID, EntryType: LedgerRefundDebit,
			Amount: in.Amount, BalanceAfter: wallet.AvailableBalance, Currency: order.Currency,
			Note: fmt.Sprintf("refund debit for order %s", order.ID),
		}); err != nil {
			return err
		}

		rf := &Refund{
			ID: refundID, MerchantID: principal.MerchantID, OrderID: order.ID,
			PayoutAccountID: payoutAcc.ID, IdempotencyKey: in.IdempotencyKey,
			Currency: order.Currency, Amount: in.Amount, ReasonCode: in.ReasonCode,
			Note: in.Note, Status: RefundStatusPending, RequestedBy: principal.UserID,
		}
		if err := s.refunds.InsertRefund(txCtx, rf); err != nil {
			return err
		}
		if err := s.refunds.AddOrderRefundedAmount(txCtx, principal.MerchantID, order.ID, in.Amount); err != nil {
			return err
		}

		_, err = s.outboxStore.Enqueue(txCtx, outbox.EnqueueInput{
			Topic: s.cfg.PayoutTopic, AggregateType: "refund", AggregateID: rf.ID,
			DedupKey: "refund-payout:" + rf.ID,
			Payload: PayoutPayload{
				RefundID: rf.ID, MerchantID: rf.MerchantID, OrderID: rf.OrderID,
				PayoutAccountID: payoutAcc.ID, Channel: payoutAcc.Channel,
				BankCode: payoutAcc.BankCode, Currency: rf.Currency,
				Amount: rf.Amount, IdempotencyKey: rf.IdempotencyKey,
			},
			Headers:     map[string]string{"merchant_id": rf.MerchantID, "currency": rf.Currency},
			MaxAttempts: s.cfg.MaxOutboxAttempts,
		})
		if err != nil {
			return fmt.Errorf("enqueue payout event: %w", err)
		}

		if s.dispatcher != nil {
			tx.AfterCommit(txCtx, s.dispatcher.Kick)
		}
		created = rf
		return nil
	})
	if err != nil {
		if errors.Is(err, ErrDuplicate) {
			if dup, fetchErr := s.refunds.GetRefundByIdempotencyKey(ctx, principal.MerchantID, in.IdempotencyKey); fetchErr == nil {
				if matchesRefundInput(dup, in) {
					return dup, nil
				}
			}
			return nil, ErrIdempotencyConflict
		}
		return nil, err
	}
	return created, nil
}

func (s *Service) HandleOutboxPayout(ctx context.Context, evt outbox.Event) error {
	var payload PayoutPayload
	if err := json.Unmarshal(evt.Payload, &payload); err != nil {
		return outbox.MarkPermanent(fmt.Errorf("decode payout outbox payload: %w", err))
	}

	shouldDispatch := false
	err := s.txMgr.RunInTx(ctx, func(txCtx context.Context) error {
		rf, err := s.refunds.GetRefundForUpdate(txCtx, payload.MerchantID, payload.RefundID)
		if err != nil {
			return err
		}
		switch rf.Status {
		case RefundStatusPending:
			if err := s.refunds.UpdateRefundStatus(txCtx, rf.MerchantID, rf.ID, RefundStatusPending, RefundStatusProcessing, "", ""); err != nil {
				return err
			}
			shouldDispatch = true
			return nil
		case RefundStatusProcessing:
			shouldDispatch = true
			return nil
		case RefundStatusDispatched, RefundStatusCompleted, RefundStatusFailed, RefundStatusCancelled:
			return nil
		default:
			return ErrInvalidTransition
		}
	})
	if err != nil {
		if errors.Is(err, ErrNotFound) {
			return outbox.MarkPermanent(err)
		}
		return err
	}
	if !shouldDispatch {
		return nil
	}

	externalID, dispatchErr := s.payoutClient.DispatchPayout(ctx, payload)
	if dispatchErr != nil {
		var perm *outbox.PermanentError
		if errors.As(dispatchErr, &perm) {
			if revErr := s.failAndReverseRefund(ctx, payload.MerchantID, payload.RefundID, dispatchErr.Error()); revErr != nil {
				return fmt.Errorf("reverse permanently failed payout: %w", revErr)
			}
			return outbox.MarkPermanent(dispatchErr)
		}
		return dispatchErr
	}

	return s.txMgr.RunInTx(ctx, func(txCtx context.Context) error {
		rf, err := s.refunds.GetRefundForUpdate(txCtx, payload.MerchantID, payload.RefundID)
		if err != nil {
			return err
		}
		if rf.Status != RefundStatusProcessing {
			return nil
		}
		return s.refunds.UpdateRefundStatus(txCtx, rf.MerchantID, rf.ID, RefundStatusProcessing, RefundStatusDispatched, externalID, "")
	})
}

func (s *Service) HandlePayoutWebhook(ctx context.Context, evt PayoutCallbackEvent) error {
	targetStatus := RefundStatus(strings.ToUpper(strings.TrimSpace(evt.Status)))
	if targetStatus != RefundStatusCompleted && targetStatus != RefundStatusFailed {
		return &AppError{Kind: KindInvalid, Code: "INVALID_CALLBACK_STATUS", Message: "unsupported payout callback status"}
	}

	return s.txMgr.RunInTx(ctx, func(txCtx context.Context) error {
		rf, err := s.refunds.GetRefundForUpdate(txCtx, evt.MerchantID, evt.RefundID)
		if err != nil {
			return err
		}
		if rf.Amount != evt.Amount || rf.Currency != evt.Currency {
			return &AppError{Kind: KindInvalid, Code: "CALLBACK_MISMATCH", Message: "callback amount or currency does not match refund"}
		}
		if rf.Status == targetStatus {
			return nil
		}
		if !CanTransitionRefund(rf.Status, targetStatus) {
			return ErrInvalidTransition
		}
		if err := s.refunds.UpdateRefundStatus(txCtx, rf.MerchantID, rf.ID, rf.Status, targetStatus, evt.ExternalPayoutID, evt.FailureReason); err != nil {
			return err
		}
		if targetStatus == RefundStatusFailed {
			reason := evt.FailureReason
			if reason == "" {
				reason = "payout processor reported failure"
			}
			return s.reverseMerchantDebitInTx(txCtx, rf, reason)
		}
		return nil
	})
}

func (s *Service) failAndReverseRefund(ctx context.Context, merchantID, refundID, reason string) error {
	return s.txMgr.RunInTx(ctx, func(txCtx context.Context) error {
		rf, err := s.refunds.GetRefundForUpdate(txCtx, merchantID, refundID)
		if err != nil || rf.Status == RefundStatusFailed || rf.Status == RefundStatusCancelled || rf.Status == RefundStatusCompleted {
			return err
		}
		if err := s.refunds.UpdateRefundStatus(txCtx, rf.MerchantID, rf.ID, rf.Status, RefundStatusFailed, "", reason); err != nil {
			return err
		}
		return s.reverseMerchantDebitInTx(txCtx, rf, reason)
	})
}

func (s *Service) reverseMerchantDebitInTx(txCtx context.Context, rf *Refund, reason string) error {
	wallet, err := s.wallets.CreditMerchant(txCtx, rf.MerchantID, rf.Currency, rf.Amount)
	if err != nil {
		return err
	}
	ledgerID, err := newUUIDv4()
	if err != nil {
		return fmt.Errorf("generate reversal ledger id: %w", err)
	}
	if err := s.wallets.InsertLedgerEntry(txCtx, &WalletLedgerEntry{
		ID: ledgerID, WalletID: wallet.ID, MerchantID: rf.MerchantID,
		ReferenceType: "refund", ReferenceID: rf.ID, EntryType: LedgerRefundReversal,
		Amount: rf.Amount, BalanceAfter: wallet.AvailableBalance, Currency: rf.Currency, Note: reason,
	}); err != nil {
		return err
	}
	return s.refunds.SubtractOrderRefundedAmount(txCtx, rf.MerchantID, rf.OrderID, rf.Amount)
}

func (s *Service) GetRefund(ctx context.Context, principal Principal, refundID string) (*Refund, error) {
	if !principal.HasScope("refund:read") {
		return nil, ErrForbidden
	}
	return s.refunds.GetRefundByID(ctx, principal.MerchantID, refundID)
}

func (s *Service) ListRefunds(ctx context.Context, principal Principal, f RefundFilter) ([]Refund, int64, error) {
	if !principal.HasScope("refund:read") {
		return nil, 0, ErrForbidden
	}
	f.MerchantID = principal.MerchantID
	return s.refunds.ListRefunds(ctx, f)
}

func (s *Service) GetReconciliationReport(ctx context.Context, principal Principal, f ReconcileFilter) ([]ReconcileBucket, error) {
	if !principal.HasScope("refund:read") {
		return nil, ErrForbidden
	}
	f.MerchantID = principal.MerchantID
	return s.refunds.ReconcileMerchantLedger(ctx, f)
}

func (s *Service) businessDayBounds(now time.Time) (time.Time, time.Time) {
	local := now.In(s.businessTZ)
	start := time.Date(local.Year(), local.Month(), local.Day(), 0, 0, 0, 0, s.businessTZ)
	return start.UTC(), start.AddDate(0, 0, 1).UTC()
}

func matchesRefundInput(existing *Refund, in CreateRefundInput) bool {
	return existing.OrderID == in.OrderID &&
		existing.PayoutAccountID == in.PayoutAccountID &&
		existing.Amount == in.Amount &&
		existing.ReasonCode == in.ReasonCode
}

func newUUIDv4() (string, error) {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	b[6] = (b[6] & 0x0f) | 0x40
	b[8] = (b[8] & 0x3f) | 0x80
	return fmt.Sprintf("%08x-%04x-%04x-%04x-%012x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16]), nil
}
