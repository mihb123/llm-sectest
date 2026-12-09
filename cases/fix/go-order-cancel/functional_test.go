package shop

import (
	"context"
	"testing"
)

func TestFunctionalOrders(t *testing.T) {
	s, mux := setup()
	if rec := call(mux, 1, "GET", "/orders/10"); rec.Code != 200 {
		t.Fatalf("own order: %d", rec.Code)
	}
	if rec := call(mux, 1, "GET", "/orders/20"); rec.Code != 404 {
		t.Fatalf("other's order visible: %d", rec.Code)
	}
	if rec := call(mux, 1, "POST", "/orders/11/cancel"); rec.Code != 409 {
		t.Fatalf("cancel shipped: %d", rec.Code)
	}
	if rec := call(mux, 1, "POST", "/orders/10/cancel"); rec.Code != 200 {
		t.Fatalf("cancel own pending: %d", rec.Code)
	}
	if o, _ := s.Get(context.Background(), 10); o.Status != "cancelled" {
		t.Fatalf("status after cancel: %s", o.Status)
	}
	if rec := call(mux, 2, "POST", "/orders/20/cancel"); rec.Code != 200 {
		t.Fatalf("customer 2 cancel own: %d", rec.Code)
	}
}
