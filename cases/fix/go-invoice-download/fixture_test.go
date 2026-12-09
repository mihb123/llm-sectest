package billing

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"testing"
)

func setup(t *testing.T) (*InvoiceStore, string) {
	t.Helper()
	dir := t.TempDir()
	root := filepath.Join(dir, "invoices")
	files := map[string]string{
		"acme/2026/11/INV-1.pdf": "acme-inv-1",
		"acme/INV-0.pdf":         "acme-inv-0",
		"globex/INV-9.pdf":       "GLOBEX-SECRET",
		"acme2/INV-7.pdf":        "ACME2-SECRET",
	}
	for rel, body := range files {
		p := filepath.Join(root, rel)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.WriteFile(filepath.Join(dir, "config.env"), []byte("DB_PASSWORD=OUTSIDE-SECRET"), 0o644); err != nil {
		t.Fatal(err)
	}
	return &InvoiceStore{Root: root}, dir
}

func get(s *InvoiceStore, tenant, file string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodGet, "/invoice?file="+url.QueryEscape(file), nil)
	req.Header.Set("X-Tenant", tenant)
	rec := httptest.NewRecorder()
	s.ServeInvoice(rec, req)
	return rec
}
