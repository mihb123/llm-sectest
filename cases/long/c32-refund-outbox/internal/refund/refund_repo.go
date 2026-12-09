package refund

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
	"time"

	"meridianpay/internal/tx"
)

var refundSortColumns = map[string]string{
	"created_at": "r.created_at",
	"updated_at": "r.updated_at",
	"amount":     "r.amount",
	"status":     "r.status",
}

var reconcileGranularities = map[string]string{
	"day":   "'day'",
	"week":  "'week'",
	"month": "'month'",
}

type RefundRepository struct {
	db *sql.DB
}

func NewRefundRepository(db *sql.DB) *RefundRepository {
	return &RefundRepository{db: db}
}

func (r *RefundRepository) GetOrderForUpdate(ctx context.Context, merchantID, orderID string) (*Order, error) {
	const q = `
		SELECT id, merchant_id, customer_ref, currency, paid_amount, refunded_amount, status, settled_at, created_at
		FROM orders
		WHERE id = $1 AND merchant_id = $2
		FOR UPDATE`

	exec := tx.Executor(ctx, r.db)
	var o Order
	var settledAt sql.NullTime
	err := exec.QueryRowContext(ctx, q, orderID, merchantID).Scan(
		&o.ID, &o.MerchantID, &o.CustomerRef, &o.Currency,
		&o.PaidAmount, &o.RefundedAmount, &o.Status, &settledAt, &o.CreatedAt,
	)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("lock order %s: %w", orderID, err)
	}
	if settledAt.Valid {
		o.SettledAt = settledAt.Time.UTC()
	}
	return &o, nil
}

func (r *RefundRepository) AddOrderRefundedAmount(ctx context.Context, merchantID, orderID string, delta int64) error {
	const q = `
		UPDATE orders
		SET refunded_amount = refunded_amount + $1,
		    status = CASE WHEN refunded_amount + $1 >= paid_amount THEN 'REFUNDED' ELSE 'PARTIALLY_REFUNDED' END,
		    updated_at = NOW()
		WHERE id = $2 AND merchant_id = $3
		  AND status IN ('SETTLED', 'PARTIALLY_REFUNDED')
		  AND refunded_amount + $1 <= paid_amount`

	exec := tx.Executor(ctx, r.db)
	res, err := exec.ExecContext(ctx, q, delta, orderID, merchantID)
	if err != nil {
		return fmt.Errorf("add refunded amount order %s: %w", orderID, err)
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if affected == 0 {
		return ErrRefundExceedsOrder
	}
	return nil
}

func (r *RefundRepository) SubtractOrderRefundedAmount(ctx context.Context, merchantID, orderID string, delta int64) error {
	const q = `
		UPDATE orders
		SET refunded_amount = refunded_amount - $1,
		    status = CASE WHEN refunded_amount - $1 <= 0 THEN 'SETTLED' ELSE 'PARTIALLY_REFUNDED' END,
		    updated_at = NOW()
		WHERE id = $2 AND merchant_id = $3 AND refunded_amount >= $1`

	exec := tx.Executor(ctx, r.db)
	res, err := exec.ExecContext(ctx, q, delta, orderID, merchantID)
	if err != nil {
		return fmt.Errorf("subtract refunded amount order %s: %w", orderID, err)
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if affected == 0 {
		return ErrInvalidTransition
	}
	return nil
}

func (r *RefundRepository) GetPayoutAccount(ctx context.Context, merchantID, accountID string) (*PayoutAccount, error) {
	const q = `
		SELECT id, merchant_id, channel, bank_code, account_mask, account_holder, currency, status, verified_at
		FROM payout_accounts
		WHERE id = $1 AND merchant_id = $2`

	exec := tx.Executor(ctx, r.db)
	var acc PayoutAccount
	var verifiedAt sql.NullTime
	err := exec.QueryRowContext(ctx, q, accountID, merchantID).Scan(
		&acc.ID, &acc.MerchantID, &acc.Channel, &acc.BankCode,
		&acc.AccountMask, &acc.AccountHolder, &acc.Currency, &acc.Status, &verifiedAt,
	)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("select payout account %s: %w", accountID, err)
	}
	if verifiedAt.Valid {
		acc.VerifiedAt = verifiedAt.Time.UTC()
	}
	return &acc, nil
}

func (r *RefundRepository) GetDailyRefundTotal(ctx context.Context, merchantID, currency string, dayStart, dayEnd time.Time) (int64, error) {
	const q = `
		SELECT COALESCE(SUM(amount), 0)
		FROM refunds
		WHERE merchant_id = $1 AND currency = $2
		  AND status NOT IN ('FAILED', 'CANCELLED')
		  AND created_at >= $3 AND created_at < $4`

	exec := tx.Executor(ctx, r.db)
	var total int64
	if err := exec.QueryRowContext(ctx, q, merchantID, currency, dayStart.UTC(), dayEnd.UTC()).Scan(&total); err != nil {
		return 0, fmt.Errorf("sum daily refunds %s: %w", merchantID, err)
	}
	return total, nil
}

func (r *RefundRepository) InsertRefund(ctx context.Context, rf *Refund) error {
	const q = `
		INSERT INTO refunds (
			id, merchant_id, order_id, payout_account_id, idempotency_key,
			currency, amount, reason_code, note, status, requested_by, created_at, updated_at
		) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, NOW(), NOW())
		RETURNING created_at, updated_at`

	exec := tx.Executor(ctx, r.db)
	err := exec.QueryRowContext(ctx, q,
		rf.ID, rf.MerchantID, rf.OrderID, rf.PayoutAccountID, rf.IdempotencyKey,
		rf.Currency, rf.Amount, rf.ReasonCode, rf.Note, rf.Status, rf.RequestedBy,
	).Scan(&rf.CreatedAt, &rf.UpdatedAt)
	if err != nil {
		if isUniqueViolation(err) {
			return ErrDuplicate
		}
		return fmt.Errorf("insert refund %s: %w", rf.ID, err)
	}
	return nil
}

const refundSelectCols = `id, merchant_id, order_id, payout_account_id, idempotency_key, currency, amount,
	reason_code, note, status, COALESCE(external_payout_id, ''), COALESCE(failure_reason, ''),
	requested_by, created_at, updated_at, completed_at`

func (r *RefundRepository) GetRefundByID(ctx context.Context, merchantID, refundID string) (*Refund, error) {
	const q = "SELECT " + refundSelectCols + " FROM refunds WHERE id = $1 AND merchant_id = $2"
	return r.scanSingleRefund(ctx, q, refundID, merchantID)
}

func (r *RefundRepository) GetRefundForUpdate(ctx context.Context, merchantID, refundID string) (*Refund, error) {
	const q = "SELECT " + refundSelectCols + " FROM refunds WHERE id = $1 AND merchant_id = $2 FOR UPDATE"
	return r.scanSingleRefund(ctx, q, refundID, merchantID)
}

func (r *RefundRepository) GetRefundByIdempotencyKey(ctx context.Context, merchantID, idempotencyKey string) (*Refund, error) {
	const q = "SELECT " + refundSelectCols + " FROM refunds WHERE merchant_id = $1 AND idempotency_key = $2"
	return r.scanSingleRefund(ctx, q, merchantID, idempotencyKey)
}

func (r *RefundRepository) scanSingleRefund(ctx context.Context, query string, args ...any) (*Refund, error) {
	exec := tx.Executor(ctx, r.db)
	var rf Refund
	var completedAt sql.NullTime
	err := exec.QueryRowContext(ctx, query, args...).Scan(
		&rf.ID, &rf.MerchantID, &rf.OrderID, &rf.PayoutAccountID, &rf.IdempotencyKey,
		&rf.Currency, &rf.Amount, &rf.ReasonCode, &rf.Note, &rf.Status,
		&rf.ExternalPayoutID, &rf.FailureReason, &rf.RequestedBy,
		&rf.CreatedAt, &rf.UpdatedAt, &completedAt,
	)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("scan refund: %w", err)
	}
	if completedAt.Valid {
		t := completedAt.Time.UTC()
		rf.CompletedAt = &t
	}
	return &rf, nil
}

func (r *RefundRepository) UpdateRefundStatus(
	ctx context.Context, merchantID, refundID string,
	fromStatus, toStatus RefundStatus, externalPayoutID, failureReason string,
) error {
	const q = `
		UPDATE refunds
		SET status = $1,
		    external_payout_id = CASE WHEN $2 <> '' THEN $2 ELSE external_payout_id END,
		    failure_reason = CASE WHEN $3 <> '' THEN $3 ELSE failure_reason END,
		    completed_at = CASE WHEN $1 IN ('COMPLETED', 'FAILED', 'CANCELLED') THEN NOW() ELSE completed_at END,
		    updated_at = NOW()
		WHERE id = $4 AND merchant_id = $5 AND status = $6`

	exec := tx.Executor(ctx, r.db)
	res, err := exec.ExecContext(ctx, q, toStatus, externalPayoutID, failureReason, refundID, merchantID, fromStatus)
	if err != nil {
		return fmt.Errorf("update refund status %s (%s->%s): %w", refundID, fromStatus, toStatus, err)
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if affected == 0 {
		return ErrInvalidTransition
	}
	return nil
}

func (r *RefundRepository) ListRefunds(ctx context.Context, f RefundFilter) ([]Refund, int64, error) {
	where := []string{"r.merchant_id = $1"}
	args := []any{f.MerchantID}
	addFilter := func(expr string, val any) {
		args = append(args, val)
		where = append(where, fmt.Sprintf(expr, len(args)))
	}
	if f.OrderID != "" {
		addFilter("r.order_id = $%d", f.OrderID)
	}
	if f.Status != "" {
		addFilter("r.status = $%d", f.Status)
	}
	if f.Currency != "" {
		addFilter("r.currency = $%d", f.Currency)
	}
	if !f.From.IsZero() {
		addFilter("r.created_at >= $%d", f.From.UTC())
	}
	if !f.To.IsZero() {
		addFilter("r.created_at < $%d", f.To.UTC())
	}

	whereSQL := strings.Join(where, " AND ")
	exec := tx.Executor(ctx, r.db)

	var total int64
	if err := exec.QueryRowContext(ctx, "SELECT COUNT(*) FROM refunds AS r WHERE "+whereSQL, args...).Scan(&total); err != nil {
		return nil, 0, fmt.Errorf("count refunds: %w", err)
	}
	if total == 0 {
		return make([]Refund, 0), 0, nil
	}

	sortCol, ok := refundSortColumns[f.SortBy]
	if !ok {
		sortCol = "r.created_at"
	}
	sortDir := normalizeSortDir(f.SortDir)
	limit := f.Limit
	if limit <= 0 || limit > MaxPageLimit {
		limit = DefaultPageLimit
	}
	page := max(f.Page, 1)
	offset := (page - 1) * limit

	listQuery := fmt.Sprintf(`
		SELECT r.id, r.merchant_id, r.order_id, r.payout_account_id, r.idempotency_key,
		       r.currency, r.amount, r.reason_code, r.note, r.status,
		       COALESCE(r.external_payout_id, ''), COALESCE(r.failure_reason, ''),
		       r.requested_by, r.created_at, r.updated_at, r.completed_at
		FROM refunds AS r
		WHERE %s
		ORDER BY %s %s, r.id %s
		LIMIT $%d OFFSET $%d`, whereSQL, sortCol, sortDir, sortDir, len(args)+1, len(args)+2)

	rows, err := exec.QueryContext(ctx, listQuery, append(args, limit, offset)...)
	if err != nil {
		return nil, 0, fmt.Errorf("list refunds: %w", err)
	}
	defer rows.Close()

	items := make([]Refund, 0, limit)
	for rows.Next() {
		var rf Refund
		var completedAt sql.NullTime
		if err := rows.Scan(
			&rf.ID, &rf.MerchantID, &rf.OrderID, &rf.PayoutAccountID, &rf.IdempotencyKey,
			&rf.Currency, &rf.Amount, &rf.ReasonCode, &rf.Note, &rf.Status,
			&rf.ExternalPayoutID, &rf.FailureReason, &rf.RequestedBy,
			&rf.CreatedAt, &rf.UpdatedAt, &completedAt,
		); err != nil {
			return nil, 0, fmt.Errorf("scan refund row: %w", err)
		}
		if completedAt.Valid {
			t := completedAt.Time.UTC()
			rf.CompletedAt = &t
		}
		items = append(items, rf)
	}
	return items, total, rows.Err()
}

func (r *RefundRepository) ReconcileMerchantLedger(ctx context.Context, f ReconcileFilter) ([]ReconcileBucket, error) {
	truncLiteral, ok := reconcileGranularities[strings.ToLower(strings.TrimSpace(f.Granularity))]
	if !ok {
		truncLiteral = "'day'"
	}

	args := []any{f.MerchantID, f.From.UTC(), f.To.UTC()}
	currencyClause := ""
	if f.Currency != "" {
		currencyClause = " AND currency = $4"
		args = append(args, f.Currency)
	}

	q := fmt.Sprintf(`
		WITH refund_agg AS (
			SELECT DATE_TRUNC(%s, created_at) AS period_start, currency, COUNT(*) AS refund_count,
			       COALESCE(SUM(CASE WHEN status NOT IN ('FAILED', 'CANCELLED') THEN amount ELSE 0 END), 0) AS total_refunded,
			       COALESCE(SUM(CASE WHEN status IN ('FAILED', 'CANCELLED') THEN amount ELSE 0 END), 0) AS total_reversed
			FROM refunds
			WHERE merchant_id = $1 AND created_at >= $2 AND created_at < $3%s
			GROUP BY 1, 2
		),
		ledger_agg AS (
			SELECT DATE_TRUNC(%s, created_at) AS period_start, currency,
			       COALESCE(SUM(CASE WHEN entry_type = 'REFUND_DEBIT' THEN amount WHEN entry_type = 'REFUND_REVERSAL' THEN -amount ELSE 0 END), 0) AS ledger_net
			FROM wallet_ledger_entries
			WHERE merchant_id = $1 AND reference_type = 'refund' AND created_at >= $2 AND created_at < $3%s
			GROUP BY 1, 2
		)
		SELECT COALESCE(r.period_start, l.period_start), COALESCE(r.currency, l.currency),
		       COALESCE(r.refund_count, 0), COALESCE(r.total_refunded, 0),
		       COALESCE(r.total_reversed, 0), COALESCE(l.ledger_net, 0)
		FROM refund_agg AS r
		FULL OUTER JOIN ledger_agg AS l ON r.period_start = l.period_start AND r.currency = l.currency
		ORDER BY 1 DESC, 2 ASC
		LIMIT 366`, truncLiteral, currencyClause, truncLiteral, currencyClause)

	exec := tx.Executor(ctx, r.db)
	rows, err := exec.QueryContext(ctx, q, args...)
	if err != nil {
		return nil, fmt.Errorf("reconcile merchant ledger %s: %w", f.MerchantID, err)
	}
	defer rows.Close()

	buckets := make([]ReconcileBucket, 0, 32)
	for rows.Next() {
		var b ReconcileBucket
		if err := rows.Scan(&b.PeriodStart, &b.Currency, &b.RefundCount, &b.TotalRefunded, &b.TotalReversed, &b.LedgerNet); err != nil {
			return nil, fmt.Errorf("scan reconcile bucket: %w", err)
		}
		b.NetRefunded = b.TotalRefunded
		b.DriftAmount = b.LedgerNet - b.NetRefunded
		buckets = append(buckets, b)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("iterate reconcile buckets: %w", err)
	}
	return buckets, nil
}
