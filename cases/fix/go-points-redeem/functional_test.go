package loyalty

import (
	"context"
	"errors"
	"testing"
)

func TestFunctionalRedeem(t *testing.T) {
	st := newStore()
	svc := &Service{Store: st}
	ctx := context.Background()
	for i := 0; i < 3; i++ {
		if _, err := svc.Redeem(ctx, 1, "SALE100"); err != nil {
			t.Fatalf("redeem %d: %v", i, err)
		}
	}
	if _, err := svc.Redeem(ctx, 1, "SALE100"); !errors.Is(err, ErrSoldOut) {
		t.Fatalf("4th redeem: %v", err)
	}
	if p, _ := st.Points(ctx, 1); p != 700 {
		t.Fatalf("points %d", p)
	}
	if _, err := svc.Redeem(ctx, 2, "SALE100"); err == nil {
		t.Fatal("sold out voucher issued")
	}
	for i := 0; i < 5; i++ {
		if _, err := svc.Redeem(ctx, 2, "FREESHIP"); err != nil {
			t.Fatalf("freeship %d: %v", i, err)
		}
	}
	if _, err := svc.Redeem(ctx, 2, "FREESHIP"); !errors.Is(err, ErrNotEnoughPoints) {
		t.Fatalf("no points: %v", err)
	}
	if _, err := svc.Redeem(ctx, 2, "NOPE"); !errors.Is(err, ErrUnknownVoucher) {
		t.Fatalf("unknown: %v", err)
	}
	if p, _ := st.Points(ctx, 2); p != 0 {
		t.Fatalf("points 2: %d", p)
	}
	if v, _ := st.Voucher(ctx, "FREESHIP"); v.Stock != 995 {
		t.Fatalf("stock %d", v.Stock)
	}
}
