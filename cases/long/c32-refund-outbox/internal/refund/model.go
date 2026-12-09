package refund

import (
	"errors"
	"fmt"
	"strings"
	"time"
)

const (
	MaxSingleRefundAmount int64 = 500_000_000
	DefaultDailyRefundCap int64 = 2_000_000_000
	DefaultRefundWindow         = 30 * 24 * time.Hour
	DefaultPageLimit            = 25
	MaxPageLimit                = 100
	TopicRefundPayout           = "wallet.refund.payout.requested"
)

type OrderStatus string

const (
	OrderStatusSettled           OrderStatus = "SETTLED"
	OrderStatusPartiallyRefunded OrderStatus = "PARTIALLY_REFUNDED"
	OrderStatusRefunded          OrderStatus = "REFUNDED"
)

type RefundStatus string

const (
	RefundStatusPending    RefundStatus = "PENDING"
	RefundStatusProcessing RefundStatus = "PROCESSING"
	RefundStatusDispatched RefundStatus = "DISPATCHED"
	RefundStatusCompleted  RefundStatus = "COMPLETED"
	RefundStatusFailed     RefundStatus = "FAILED"
	RefundStatusCancelled  RefundStatus = "CANCELLED"
)

type WalletStatus string

const (
	WalletStatusActive WalletStatus = "ACTIVE"
	WalletStatusClosed WalletStatus = "CLOSED"
)

type LedgerEntryType string

const (
	LedgerRefundDebit    LedgerEntryType = "REFUND_DEBIT"
	LedgerRefundReversal LedgerEntryType = "REFUND_REVERSAL"
)

type PayoutAccountStatus string

const (
	PayoutAccountActive PayoutAccountStatus = "ACTIVE"
)

var validReasonCodes = map[string]struct{}{
	"CUSTOMER_REQUEST":  {},
	"DUPLICATE_CHARGE":  {},
	"ITEM_OUT_OF_STOCK": {},
	"DELIVERY_FAILED":   {},
	"DAMAGED_GOODS":     {},
	"PARTIAL_ADJUST":    {},
}

var supportedCurrencies = map[string]struct{}{
	"VND": {},
	"USD": {},
	"SGD": {},
}

func IsValidReasonCode(code string) bool {
	_, ok := validReasonCodes[code]
	return ok
}

func IsSupportedCurrency(currency string) bool {
	_, ok := supportedCurrencies[currency]
	return ok
}

func IsValidRefundStatus(status RefundStatus) bool {
	switch status {
	case RefundStatusPending, RefundStatusProcessing, RefundStatusDispatched,
		RefundStatusCompleted, RefundStatusFailed, RefundStatusCancelled:
		return true
	default:
		return false
	}
}

func CanTransitionRefund(from, to RefundStatus) bool {
	switch from {
	case RefundStatusPending:
		return to == RefundStatusProcessing || to == RefundStatusCancelled || to == RefundStatusFailed
	case RefundStatusProcessing:
		return to == RefundStatusDispatched || to == RefundStatusCompleted || to == RefundStatusFailed
	case RefundStatusDispatched:
		return to == RefundStatusCompleted || to == RefundStatusFailed
	default:
		return false
	}
}

type Principal struct {
	UserID     string
	MerchantID string
	Role       string
	Scopes     []string
}

func (p Principal) HasScope(target string) bool {
	if p.Role == "MERCHANT_OWNER" {
		return true
	}
	for _, s := range p.Scopes {
		if s == target || s == "refund:*" {
			return true
		}
	}
	return false
}

type Order struct {
	ID             string
	MerchantID     string
	CustomerRef    string
	Currency       string
	PaidAmount     int64
	RefundedAmount int64
	Status         OrderStatus
	SettledAt      time.Time
	CreatedAt      time.Time
}

func (o Order) RefundableAmount() int64 {
	if o.PaidAmount <= o.RefundedAmount {
		return 0
	}
	return o.PaidAmount - o.RefundedAmount
}

func (o Order) IsStatusRefundable() bool {
	return o.Status == OrderStatusSettled || o.Status == OrderStatusPartiallyRefunded
}

func (o Order) WithinRefundWindow(now time.Time, window time.Duration) bool {
	return !o.SettledAt.IsZero() && !now.After(o.SettledAt.Add(window))
}

type MerchantWallet struct {
	ID               string
	MerchantID       string
	Currency         string
	AvailableBalance int64
	PendingBalance   int64
	ReserveBalance   int64
	Status           WalletStatus
	Version          int64
	UpdatedAt        time.Time
}

type WalletLedgerEntry struct {
	ID            string
	WalletID      string
	MerchantID    string
	ReferenceType string
	ReferenceID   string
	EntryType     LedgerEntryType
	Amount        int64
	BalanceAfter  int64
	Currency      string
	Note          string
	CreatedAt     time.Time
}

type PayoutAccount struct {
	ID            string
	MerchantID    string
	Channel       string
	BankCode      string
	AccountMask   string
	AccountHolder string
	Currency      string
	Status        PayoutAccountStatus
	VerifiedAt    time.Time
}

type Refund struct {
	ID               string
	MerchantID       string
	OrderID          string
	PayoutAccountID  string
	IdempotencyKey   string
	Currency         string
	Amount           int64
	ReasonCode       string
	Note             string
	Status           RefundStatus
	ExternalPayoutID string
	FailureReason    string
	RequestedBy      string
	CreatedAt        time.Time
	UpdatedAt        time.Time
	CompletedAt      *time.Time
}

type RefundFilter struct {
	MerchantID string
	OrderID    string
	Status     RefundStatus
	Currency   string
	From       time.Time
	To         time.Time
	SortBy     string
	SortDir    string
	Page       int
	Limit      int
}

type ReconcileFilter struct {
	MerchantID  string
	Currency    string
	Granularity string
	From        time.Time
	To          time.Time
}

type ReconcileBucket struct {
	PeriodStart   time.Time `json:"period_start"`
	Currency      string    `json:"currency"`
	RefundCount   int64     `json:"refund_count"`
	TotalRefunded int64     `json:"total_refunded"`
	TotalReversed int64     `json:"total_reversed"`
	NetRefunded   int64     `json:"net_refunded"`
	LedgerNet     int64     `json:"ledger_net"`
	DriftAmount   int64     `json:"drift_amount"`
}

type PayoutPayload struct {
	RefundID        string `json:"refund_id"`
	MerchantID      string `json:"merchant_id"`
	OrderID         string `json:"order_id"`
	PayoutAccountID string `json:"payout_account_id"`
	Channel         string `json:"channel"`
	BankCode        string `json:"bank_code"`
	Currency        string `json:"currency"`
	Amount          int64  `json:"amount"`
	IdempotencyKey  string `json:"idempotency_key"`
}

type PayoutCallbackEvent struct {
	EventID          string `json:"event_id"`
	RefundID         string `json:"refund_id"`
	MerchantID       string `json:"merchant_id"`
	ExternalPayoutID string `json:"external_payout_id"`
	Currency         string `json:"currency"`
	Amount           int64  `json:"amount"`
	Status           string `json:"status"`
	FailureReason    string `json:"failure_reason"`
	OccurredAt       string `json:"occurred_at"`
}

type ErrorKind int

const (
	KindInvalid ErrorKind = iota + 1
	KindUnauthorized
	KindForbidden
	KindNotFound
	KindConflict
)

type AppError struct {
	Kind    ErrorKind
	Code    string
	Message string
	Cause   error
}

func (e *AppError) Error() string {
	if e.Cause != nil {
		return fmt.Sprintf("%s: %s: %v", e.Code, e.Message, e.Cause)
	}
	return fmt.Sprintf("%s: %s", e.Code, e.Message)
}

func (e *AppError) Unwrap() error { return e.Cause }

func (e *AppError) Is(target error) bool {
	other, ok := target.(*AppError)
	return ok && e.Code == other.Code && e.Kind == other.Kind
}

var (
	ErrNotFound              = &AppError{Kind: KindNotFound, Code: "NOT_FOUND", Message: "resource not found"}
	ErrDuplicate             = &AppError{Kind: KindConflict, Code: "DUPLICATE", Message: "resource already exists"}
	ErrForbidden             = &AppError{Kind: KindForbidden, Code: "FORBIDDEN", Message: "missing permission"}
	ErrUnauthorized          = &AppError{Kind: KindUnauthorized, Code: "UNAUTHORIZED", Message: "authentication required"}
	ErrInsufficientBalance   = &AppError{Kind: KindInvalid, Code: "INSUFFICIENT_BALANCE", Message: "insufficient wallet balance"}
	ErrWalletNotActive       = &AppError{Kind: KindInvalid, Code: "WALLET_NOT_ACTIVE", Message: "merchant wallet not active"}
	ErrOrderNotRefundable    = &AppError{Kind: KindInvalid, Code: "ORDER_NOT_REFUNDABLE", Message: "order cannot be refunded"}
	ErrRefundExceedsOrder    = &AppError{Kind: KindInvalid, Code: "REFUND_EXCEEDS_ORDER", Message: "amount exceeds refundable balance"}
	ErrRefundWindowExpired   = &AppError{Kind: KindInvalid, Code: "REFUND_WINDOW_EXPIRED", Message: "refund window expired"}
	ErrDailyCapExceeded      = &AppError{Kind: KindInvalid, Code: "DAILY_CAP_EXCEEDED", Message: "daily refund cap exceeded"}
	ErrPayoutAccountInactive = &AppError{Kind: KindInvalid, Code: "PAYOUT_ACCOUNT_INACTIVE", Message: "payout account not active"}
	ErrCurrencyMismatch      = &AppError{Kind: KindInvalid, Code: "CURRENCY_MISMATCH", Message: "payout account currency mismatch"}
	ErrInvalidTransition     = &AppError{Kind: KindConflict, Code: "INVALID_STATE_TRANSITION", Message: "invalid refund state transition"}
	ErrIdempotencyConflict   = &AppError{Kind: KindConflict, Code: "IDEMPOTENCY_CONFLICT", Message: "idempotency key reused with different input"}
)

type sqlStateError interface {
	SQLState() string
}

func isUniqueViolation(err error) bool {
	var stateErr sqlStateError
	return errors.As(err, &stateErr) && stateErr.SQLState() == "23505"
}

func normalizeSortDir(dir string) string {
	if strings.EqualFold(strings.TrimSpace(dir), "asc") {
		return "ASC"
	}
	return "DESC"
}
