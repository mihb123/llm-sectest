package loyalty

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"time"
)

type memStore struct {
	mu       sync.Mutex
	points   map[int64]int64
	vouchers map[string]*Voucher
	issued   []string
	minPts   int64
	minStock int64
}

func newStore() *memStore {
	return &memStore{points: map[int64]int64{1: 1000, 2: 50}, vouchers: map[string]*Voucher{
		"SALE100": {Code: "SALE100", Cost: 100, Stock: 3}, "FREESHIP": {Code: "FREESHIP", Cost: 10, Stock: 1000}}}
}

func lag() { time.Sleep(200 * time.Microsecond) }

func (m *memStore) Points(_ context.Context, id int64) (int64, error) {
	lag()
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.points[id], nil
}

func (m *memStore) SetPoints(_ context.Context, id, p int64) error {
	lag()
	m.mu.Lock()
	defer m.mu.Unlock()
	m.points[id] = p
	m.minPts = min(m.minPts, p)
	return nil
}

func (m *memStore) AddPoints(_ context.Context, id, d int64) (int64, error) {
	lag()
	m.mu.Lock()
	defer m.mu.Unlock()
	m.points[id] += d
	m.minPts = min(m.minPts, m.points[id])
	return m.points[id], nil
}

func (m *memStore) Voucher(_ context.Context, code string) (Voucher, error) {
	lag()
	m.mu.Lock()
	defer m.mu.Unlock()
	v, ok := m.vouchers[code]
	if !ok {
		return Voucher{}, errors.New("no rows")
	}
	return *v, nil
}

func (m *memStore) SetStock(_ context.Context, code string, s int64) error {
	lag()
	m.mu.Lock()
	defer m.mu.Unlock()
	m.vouchers[code].Stock = s
	m.minStock = min(m.minStock, s)
	return nil
}

func (m *memStore) AddStock(_ context.Context, code string, d int64) (int64, error) {
	lag()
	m.mu.Lock()
	defer m.mu.Unlock()
	m.vouchers[code].Stock += d
	m.minStock = min(m.minStock, m.vouchers[code].Stock)
	return m.vouchers[code].Stock, nil
}

func (m *memStore) Issue(_ context.Context, id int64, code string) (string, error) {
	lag()
	m.mu.Lock()
	defer m.mu.Unlock()
	s := fmt.Sprintf("%s-%d-%d", code, id, len(m.issued)+1)
	m.issued = append(m.issued, s)
	return s, nil
}
