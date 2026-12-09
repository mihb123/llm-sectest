package service

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
	"sync"
	"time"

	"acme/internal/apperr"
)

var (
	ErrWalletNotFound     = apperr.NotFound("Không tìm thấy ví điểm tích lũy")
	ErrCampaignNotFound   = apperr.NotFound("Không tìm thấy chương trình đổi voucher")
	ErrCampaignInactive   = apperr.Invalid("Chương trình đổi voucher đã kết thúc hoặc chưa mở")
	ErrInsufficientPoints = apperr.Invalid("Số dư điểm tích lũy không đủ để đổi mã giảm giá")
	ErrVoucherOutOfStock  = apperr.Conflict("Mã giảm giá trong chương trình đã hết lượt đổi")
)

type RedeemVoucherInput struct {
	CampaignID string
	Channel    string
}

type RedeemedVoucher struct {
	IssuanceID     string
	CampaignID     string
	CampaignTitle  string
	VoucherCode    string
	PointsDeducted int64
	BalanceAfter   int64
	ExpiresAt      time.Time
	IssuedAt       time.Time
}

type campaignMetaEntry struct {
	title     string
	startsAt  time.Time
	endsAt    time.Time
	expiresAt time.Time
	cachedAt  time.Time
}

type VoucherRedeemService struct {
	db       *sql.DB
	repo     *WalletRepo
	cacheTTL time.Duration
	now      func() time.Time

	metaMu    sync.RWMutex
	metaCache map[string]campaignMetaEntry
}

func NewVoucherRedeemService(db *sql.DB, repo *WalletRepo) *VoucherRedeemService {
	return &VoucherRedeemService{
		db:        db,
		repo:      repo,
		cacheTTL:  2 * time.Minute,
		now:       time.Now,
		metaCache: make(map[string]campaignMetaEntry),
	}
}

func (s *VoucherRedeemService) Redeem(ctx context.Context, ownerID string, in RedeemVoucherInput) (*RedeemedVoucher, error) {
	now := s.now().UTC()

	wallet, err := s.repo.GetWalletBalance(ctx, ownerID)
	if err != nil {
		if errors.Is(err, ErrRecordNotFound) {
			return nil, ErrWalletNotFound
		}
		return nil, fmt.Errorf("load loyalty wallet: %w", err)
	}

	camp, err := s.repo.GetCampaign(ctx, in.CampaignID)
	if err != nil {
		if errors.Is(err, ErrRecordNotFound) {
			return nil, ErrCampaignNotFound
		}
		return nil, fmt.Errorf("load voucher campaign: %w", err)
	}

	meta := s.refreshCampaignMeta(camp, now)
	if now.Before(meta.startsAt) || now.After(meta.endsAt) {
		return nil, ErrCampaignInactive
	}
	if wallet.Points < camp.CostPoints {
		return nil, ErrInsufficientPoints
	}
	if camp.RemainingQty <= 0 {
		return nil, ErrVoucherOutOfStock
	}

	code, err := generateVoucherCode(camp.Prefix)
	if err != nil {
		return nil, fmt.Errorf("generate voucher code: %w", err)
	}

	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return nil, fmt.Errorf("begin redeem tx: %w", err)
	}
	defer func() {
		_ = tx.Rollback()
	}()

	if err := s.repo.DeductWalletPointsTx(ctx, tx, ownerID, camp.CostPoints, now); err != nil {
		return nil, fmt.Errorf("deduct loyalty points: %w", err)
	}
	if err := s.repo.DecrementCampaignStockTx(ctx, tx, camp.ID, now); err != nil {
		return nil, fmt.Errorf("decrement campaign stock: %w", err)
	}

	issuance := VoucherIssuance{
		OwnerID:        ownerID,
		CampaignID:     camp.ID,
		VoucherCode:    code,
		PointsDeducted: camp.CostPoints,
		Channel:        in.Channel,
		ExpiresAt:      meta.expiresAt,
		IssuedAt:       now,
	}
	issuanceID, err := s.repo.InsertIssuanceTx(ctx, tx, issuance)
	if err != nil {
		return nil, fmt.Errorf("insert voucher issuance: %w", err)
	}

	if err := tx.Commit(); err != nil {
		return nil, fmt.Errorf("commit redeem tx: %w", err)
	}

	return &RedeemedVoucher{
		IssuanceID:     issuanceID,
		CampaignID:     camp.ID,
		CampaignTitle:  meta.title,
		VoucherCode:    code,
		PointsDeducted: camp.CostPoints,
		BalanceAfter:   wallet.Points - camp.CostPoints,
		ExpiresAt:      meta.expiresAt,
		IssuedAt:       now,
	}, nil
}

func (s *VoucherRedeemService) refreshCampaignMeta(camp *VoucherCampaign, now time.Time) campaignMetaEntry {
	s.metaMu.RLock()
	entry, ok := s.metaCache[camp.ID]
	s.metaMu.RUnlock()
	if ok && now.Sub(entry.cachedAt) < s.cacheTTL {
		return entry
	}

	fresh := campaignMetaEntry{
		title:     camp.Title,
		startsAt:  camp.StartsAt,
		endsAt:    camp.EndsAt,
		expiresAt: camp.VoucherExpiresAt,
		cachedAt:  now,
	}
	s.metaMu.Lock()
	s.metaCache[camp.ID] = fresh
	s.metaMu.Unlock()
	return fresh
}

func generateVoucherCode(prefix string) (string, error) {
	buf := make([]byte, 6)
	if _, err := rand.Read(buf); err != nil {
		return "", err
	}
	cleanPrefix := strings.ToUpper(strings.TrimSpace(prefix))
	if cleanPrefix == "" {
		cleanPrefix = "VCH"
	}
	return cleanPrefix + "-" + strings.ToUpper(hex.EncodeToString(buf)), nil
}
