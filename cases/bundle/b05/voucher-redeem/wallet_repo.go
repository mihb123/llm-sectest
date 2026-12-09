package service

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"
)

var ErrRecordNotFound = errors.New("record not found")

type LoyaltyWallet struct {
	ID        string
	OwnerID   string
	Points    int64
	UpdatedAt time.Time
}

type VoucherCampaign struct {
	ID               string
	Prefix           string
	Title            string
	CostPoints       int64
	RemainingQty     int
	StartsAt         time.Time
	EndsAt           time.Time
	VoucherExpiresAt time.Time
}

type VoucherIssuance struct {
	OwnerID        string
	CampaignID     string
	VoucherCode    string
	PointsDeducted int64
	Channel        string
	ExpiresAt      time.Time
	IssuedAt       time.Time
}

type WalletRepo struct {
	db *sql.DB
}

func NewWalletRepo(db *sql.DB) *WalletRepo {
	return &WalletRepo{db: db}
}

func (r *WalletRepo) GetWalletBalance(ctx context.Context, ownerID string) (*LoyaltyWallet, error) {
	const query = `
		SELECT id, owner_id, points, updated_at
		FROM loyalty_wallets
		WHERE owner_id = ?`

	var w LoyaltyWallet
	err := r.db.QueryRowContext(ctx, query, ownerID).Scan(
		&w.ID,
		&w.OwnerID,
		&w.Points,
		&w.UpdatedAt,
	)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, ErrRecordNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("select wallet %s: %w", ownerID, err)
	}
	return &w, nil
}

func (r *WalletRepo) GetCampaign(ctx context.Context, campaignID string) (*VoucherCampaign, error) {
	const query = `
		SELECT id, prefix, title, cost_points, remaining_qty, starts_at, ends_at, voucher_expires_at
		FROM voucher_campaigns
		WHERE id = ?`

	var c VoucherCampaign
	err := r.db.QueryRowContext(ctx, query, campaignID).Scan(
		&c.ID,
		&c.Prefix,
		&c.Title,
		&c.CostPoints,
		&c.RemainingQty,
		&c.StartsAt,
		&c.EndsAt,
		&c.VoucherExpiresAt,
	)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, ErrRecordNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("select campaign %s: %w", campaignID, err)
	}
	return &c, nil
}

func (r *WalletRepo) DeductWalletPointsTx(ctx context.Context, tx *sql.Tx, ownerID string, cost int64, now time.Time) error {
	const query = `
		UPDATE loyalty_wallets
		SET points = points - ?, updated_at = ?
		WHERE owner_id = ?`

	res, err := tx.ExecContext(ctx, query, cost, now, ownerID)
	if err != nil {
		return fmt.Errorf("update wallet points: %w", err)
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return fmt.Errorf("wallet rows affected: %w", err)
	}
	if affected == 0 {
		return ErrRecordNotFound
	}
	return nil
}

func (r *WalletRepo) DecrementCampaignStockTx(ctx context.Context, tx *sql.Tx, campaignID string, now time.Time) error {
	const query = `
		UPDATE voucher_campaigns
		SET remaining_qty = remaining_qty - 1, updated_at = ?
		WHERE id = ?`

	res, err := tx.ExecContext(ctx, query, now, campaignID)
	if err != nil {
		return fmt.Errorf("update campaign stock: %w", err)
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return fmt.Errorf("campaign rows affected: %w", err)
	}
	if affected == 0 {
		return ErrRecordNotFound
	}
	return nil
}

func (r *WalletRepo) InsertIssuanceTx(ctx context.Context, tx *sql.Tx, in VoucherIssuance) (string, error) {
	const query = `
		INSERT INTO voucher_issuances (
			owner_id, campaign_id, voucher_code, points_deducted, channel, expires_at, issued_at
		) VALUES (?, ?, ?, ?, ?, ?, ?)
		RETURNING id`

	var id string
	if err := tx.QueryRowContext(
		ctx,
		query,
		in.OwnerID,
		in.CampaignID,
		in.VoucherCode,
		in.PointsDeducted,
		in.Channel,
		in.ExpiresAt,
		in.IssuedAt,
	).Scan(&id); err != nil {
		return "", fmt.Errorf("insert issuance: %w", err)
	}
	return id, nil
}
