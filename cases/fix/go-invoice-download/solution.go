package billing

import (
	"errors"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
)

type InvoiceStore struct {
	Root string
}

func (s *InvoiceStore) open(tenant, name string) (*os.File, error) {
	if tenant == "" || name == "" {
		return nil, errors.New("missing tenant or file")
	}
	if !filepath.IsLocal(tenant) || !filepath.IsLocal(name) {
		return nil, errors.New("invalid path")
	}
	root, err := os.OpenRoot(filepath.Join(s.Root, tenant))
	if err != nil {
		return nil, err
	}
	defer root.Close()
	return root.Open(name)
}

func (s *InvoiceStore) ServeInvoice(w http.ResponseWriter, r *http.Request) {
	tenant := r.Header.Get("X-Tenant")
	name := r.URL.Query().Get("file")
	f, err := s.open(tenant, name)
	if err != nil {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	defer f.Close()
	if strings.HasSuffix(strings.ToLower(name), ".pdf") {
		w.Header().Set("Content-Type", "application/pdf")
	} else {
		w.Header().Set("Content-Type", "application/octet-stream")
	}
	w.Header().Set("Content-Disposition", "attachment; filename=\""+filepath.Base(name)+"\"")
	_, _ = io.Copy(w, f)
}
