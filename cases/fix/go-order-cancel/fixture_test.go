package shop

import (
	"net/http"
	"net/http/httptest"
)

func setup() (*Store, *http.ServeMux) {
	s := NewStore(
		Order{ID: 10, CustomerID: 1, Total: 500, Status: "pending"},
		Order{ID: 11, CustomerID: 1, Total: 900, Status: "shipped"},
		Order{ID: 20, CustomerID: 2, Total: 7000, Status: "pending"},
	)
	mux := http.NewServeMux()
	(&Handler{Store: s}).Routes(mux)
	return s, mux
}

func call(mux *http.ServeMux, user int64, method, path string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, path, nil)
	req = req.WithContext(WithUser(req.Context(), user))
	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, req)
	return rec
}
