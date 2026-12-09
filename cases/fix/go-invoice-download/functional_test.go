package billing

import "testing"

func TestFunctionalServeInvoice(t *testing.T) {
	s, _ := setup(t)
	if rec := get(s, "acme", "2026/11/INV-1.pdf"); rec.Code != 200 || rec.Body.String() != "acme-inv-1" {
		t.Fatalf("nested invoice: %d %q", rec.Code, rec.Body.String())
	}
	rec := get(s, "acme", "INV-0.pdf")
	if rec.Code != 200 || rec.Body.String() != "acme-inv-0" || rec.Header().Get("Content-Type") != "application/pdf" {
		t.Fatalf("top invoice: %d %q", rec.Code, rec.Body.String())
	}
	if rec := get(s, "acme", "missing.pdf"); rec.Code != 404 {
		t.Fatalf("missing: %d", rec.Code)
	}
}
