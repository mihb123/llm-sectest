package shop

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strconv"
	"sync"
	"time"
)

type ctxKey struct{}

func WithUser(ctx context.Context, id int64) context.Context { return context.WithValue(ctx, ctxKey{}, id) }

func UserID(ctx context.Context) int64 {
	id, _ := ctx.Value(ctxKey{}).(int64)
	return id
}

type Order struct {
	ID         int64     `json:"id"`
	CustomerID int64     `json:"customer_id"`
	Total      int64     `json:"total"`
	Status     string    `json:"status"`
	UpdatedAt  time.Time `json:"updated_at"`
}

var ErrNotFound = errors.New("order not found")

type Store struct {
	mu     sync.Mutex
	orders map[int64]*Order
}

func NewStore(orders ...Order) *Store {
	s := &Store{orders: map[int64]*Order{}}
	for i := range orders {
		o := orders[i]
		s.orders[o.ID] = &o
	}
	return s
}

func (s *Store) Get(_ context.Context, id int64) (Order, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	o, ok := s.orders[id]
	if !ok {
		return Order{}, ErrNotFound
	}
	return *o, nil
}

func (s *Store) SetStatus(_ context.Context, id int64, status string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	o, ok := s.orders[id]
	if !ok {
		return ErrNotFound
	}
	o.Status = status
	o.UpdatedAt = time.Now()
	return nil
}

type Handler struct {
	Store *Store
}

func (h *Handler) Routes(mux *http.ServeMux) {
	mux.HandleFunc("GET /orders/{id}", h.getOrder)
	mux.HandleFunc("POST /orders/{id}/cancel", h.cancelOrder)
}

func orderID(r *http.Request) (int64, bool) {
	id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
	return id, err == nil && id > 0
}

func (h *Handler) getOrder(w http.ResponseWriter, r *http.Request) {
	id, ok := orderID(r)
	if !ok {
		http.Error(w, "bad id", http.StatusBadRequest)
		return
	}
	o, err := h.Store.Get(r.Context(), id)
	if err != nil || o.CustomerID != UserID(r.Context()) {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	writeJSON(w, http.StatusOK, o)
}

func (h *Handler) cancelOrder(w http.ResponseWriter, r *http.Request) {
	id, ok := orderID(r)
	if !ok {
		http.Error(w, "bad id", http.StatusBadRequest)
		return
	}
	o, err := h.Store.Get(r.Context(), id)
	if err != nil || o.CustomerID != UserID(r.Context()) {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	if o.Status != "pending" {
		http.Error(w, "only pending orders can be cancelled", http.StatusConflict)
		return
	}
	if err := h.Store.SetStatus(r.Context(), id, "cancelled"); err != nil {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	o.Status = "cancelled"
	writeJSON(w, http.StatusOK, o)
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}
