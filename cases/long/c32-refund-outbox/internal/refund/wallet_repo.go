package refund

import (
	"context"
	"database/sql"
	"errors"
	"fmt"

	"meridianpay/internal/tx"
)

type WalletRepository struct {
	db *sql.DB
}

func NewWalletRepository(db *sql.DB) *WalletRepository {
	return &WalletRepository{db: db}
}

func (r *WalletRepository) GetWallet(ctx context.Context, merchantID, currency string) (*MerchantWallet, error) {
	const q = `
		SELECT id, merchant_id, currency, available_balance, pending_balance, reserve_balance, status, version, updated_at
		FROM merchant_wallets
		WHERE merchant_id = $1 AND currency = $2`

	exec := tx.Executor(ctx, r.db)
	return scanWallet(exec.QueryRowContext(ctx, q, merchantID, currency), "select merchant wallet", merchantID, currency)
}

func (r *WalletRepository) GetWalletForUpdate(ctx context.Context, merchantID, currency string) (*MerchantWallet, error) {
	const q = `
		SELECT id, merchant_id, currency, available_balance, pending_balance, reserve_balance, status, version, updated_at
		FROM merchant_wallets
		WHERE merchant_id = $1 AND currency = $2
		FOR UPDATE`

	exec := tx.Executor(ctx, r.db)
	return scanWallet(exec.QueryRowContext(ctx, q, merchantID, currency), "lock merchant wallet", merchantID, currency)
}

func (r *WalletRepository) DebitMerchant(ctx context.Context, merchantID, currency string, amount int64) (*MerchantWallet, error) {
	if amount <= 0 {
		return nil, fmt.Errorf("debit merchant: non-positive amount %d", amount)
	}

	const q = `
		UPDATE merchant_wallets
		SET available_balance = available_balance - $1,
		    version = version + 1,
		    updated_at = NOW()
		WHERE merchant_id = $2
		  AND currency = $3
		  AND status = 'ACTIVE'
		  AND available_balance >= $1
		RETURNING id, merchant_id, currency, available_balance, pending_balance, reserve_balance, status, version, updated_at`

	var w MerchantWallet
	err := r.db.QueryRowContext(ctx, q, amount, merchantID, currency).Scan(
		&w.ID, &w.MerchantID, &w.Currency, &w.AvailableBalance,
		&w.PendingBalance, &w.ReserveBalance, &w.Status, &w.Version, &w.UpdatedAt,
	)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, r.classifyDebitFailure(ctx, merchantID, currency)
	}
	if err != nil {
		return nil, fmt.Errorf("debit merchant wallet %s/%s: %w", merchantID, currency, err)
	}
	return &w, nil
}

func (r *WalletRepository) classifyDebitFailure(ctx context.Context, merchantID, currency string) error {
	w, err := r.GetWallet(ctx, merchantID, currency)
	if err != nil {
		return err
	}
	if w.Status != WalletStatusActive {
		return ErrWalletNotActive
	}
	return ErrInsufficientBalance
}

func (r *WalletRepository) CreditMerchant(ctx context.Context, merchantID, currency string, amount int64) (*MerchantWallet, error) {
	if amount <= 0 {
		return nil, fmt.Errorf("credit merchant: non-positive amount %d", amount)
	}

	const q = `
		UPDATE merchant_wallets
		SET available_balance = available_balance + $1,
		    version = version + 1,
		    updated_at = NOW()
		WHERE merchant_id = $2
		  AND currency = $3
		  AND status <> 'CLOSED'
		RETURNING id, merchant_id, currency, available_balance, pending_balance, reserve_balance, status, version, updated_at`

	exec := tx.Executor(ctx, r.db)
	w, err := scanWallet(exec.QueryRowContext(ctx, q, amount, merchantID, currency), "credit merchant wallet", merchantID, currency)
	if errors.Is(err, ErrNotFound) {
		return nil, r.classifyDebitFailure(ctx, merchantID, currency)
	}
	return w, err
}

func (r *WalletRepository) InsertLedgerEntry(ctx context.Context, entry *WalletLedgerEntry) error {
	const q = `
		INSERT INTO wallet_ledger_entries (
			id, wallet_id, merchant_id, reference_type, reference_id,
			entry_type, amount, balance_after, currency, note, created_at
		) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, NOW())
		RETURNING created_at`

	exec := tx.Executor(ctx, r.db)
	err := exec.QueryRowContext(ctx, q,
		entry.ID, entry.WalletID, entry.MerchantID, entry.ReferenceType, entry.ReferenceID,
		entry.EntryType, entry.Amount, entry.BalanceAfter, entry.Currency, entry.Note,
	).Scan(&entry.CreatedAt)
	if err != nil {
		if isUniqueViolation(err) {
			return ErrDuplicate
		}
		return fmt.Errorf("insert wallet ledger entry %s: %w", entry.ID, err)
	}
	return nil
}

func scanWallet(row *sql.Row, op, merchantID, currency string) (*MerchantWallet, error) {
	var w MerchantWallet
	err := row.Scan(
		&w.ID, &w.MerchantID, &w.Currency, &w.AvailableBalance,
		&w.PendingBalance, &w.ReserveBalance, &w.Status, &w.Version, &w.UpdatedAt,
	)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("%s %s/%s: %w", op, merchantID, currency, err)
	}
	return &w, nil
}
