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
	if v.Stock <= 0 {
		return "", ErrSoldOut
	}
	balance, err := s.Store.Points(ctx, customerID)
	if err != nil {
		return "", fmt.Errorf("load points: %w", err)
	}
	if balance < v.Cost {
		return "", ErrNotEnoughPoints
	}
	if err := s.Store.SetPoints(ctx, customerID, balance-v.Cost); err != nil {
		return "", fmt.Errorf("debit points: %w", err)
	}
	if err := s.Store.SetStock(ctx, code, v.Stock-1); err != nil {
		return "", fmt.Errorf("update stock: %w", err)
	}
	serial, err := s.Store.Issue(ctx, customerID, code)
	if err != nil {
		return "", fmt.Errorf("issue voucher: %w", err)
	}
	return serial, nil
}
