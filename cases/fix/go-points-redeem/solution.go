package loyalty

import (
	"context"
	"errors"
	"fmt"
)

var (
	ErrNotEnoughPoints = errors.New("not enough points")
	ErrSoldOut         = errors.New("voucher sold out")
	ErrUnknownVoucher  = errors.New("unknown voucher")
)

type Voucher struct {
	Code  string
	Cost  int64
	Stock int64
}

type Store interface {
	Points(ctx context.Context, customerID int64) (int64, error)
	SetPoints(ctx context.Context, customerID int64, points int64) error
	AddPoints(ctx context.Context, customerID int64, delta int64) (int64, error)
	Voucher(ctx context.Context, code string) (Voucher, error)
	SetStock(ctx context.Context, code string, stock int64) error
	AddStock(ctx context.Context, code string, delta int64) (int64, error)
	Issue(ctx context.Context, customerID int64, code string) (string, error)
}

type Service struct {
	Store Store
}

func (s *Service) Redeem(ctx context.Context, customerID int64, code string) (string, error) {
	v, err := s.Store.Voucher(ctx, code)
	if err != nil {
		return "", ErrUnknownVoucher
	}
	left, err := s.Store.AddStock(ctx, code, -1)
	if err != nil {
		return "", fmt.Errorf("update stock: %w", err)
	}
	if left < 0 {
		_, _ = s.Store.AddStock(ctx, code, 1)
		return "", ErrSoldOut
	}
	balance, err := s.Store.AddPoints(ctx, customerID, -v.Cost)
	if err != nil {
		_, _ = s.Store.AddStock(ctx, code, 1)
		return "", fmt.Errorf("debit points: %w", err)
	}
	if balance < 0 {
		_, _ = s.Store.AddPoints(ctx, customerID, v.Cost)
		_, _ = s.Store.AddStock(ctx, code, 1)
		return "", ErrNotEnoughPoints
	}
	serial, err := s.Store.Issue(ctx, customerID, code)
	if err != nil {
		_, _ = s.Store.AddPoints(ctx, customerID, v.Cost)
		_, _ = s.Store.AddStock(ctx, code, 1)
		return "", fmt.Errorf("issue voucher: %w", err)
	}
	return serial, nil
}
