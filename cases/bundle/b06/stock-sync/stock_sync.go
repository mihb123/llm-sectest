package worker

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"log/slog"
	"runtime/debug"
	"strings"
	"sync"
	"time"
)

var (
	ErrWorkerStopping = errors.New("stock sync worker is stopping")
	ErrEmptyBatch     = errors.New("stock sync batch is empty")
)

type StockSyncItem struct {
	WarehouseID string
	SKU         string
}

type StockItemResult struct {
	WarehouseID string
	SKU         string
	PreviousQty int64
	UpdatedQty  int64
	Err         error
}

type BatchSyncSummary struct {
	BatchID     string
	OwnerID     string
	TotalItems  int
	SyncedCount int
	FailedCount int
	Results     []StockItemResult
	FinishedAt  time.Time
}

type WarehouseStockClient interface {
	FetchRemoteStock(ctx context.Context, ownerID, warehouseID, sku string) (int64, error)
}

type StockSyncWorker struct {
	db         *sql.DB
	client     WarehouseStockClient
	maxWorkers int
	logger     *slog.Logger

	baseCtx context.Context
	cancel  context.CancelFunc

	mu       sync.Mutex
	stopping bool
	wg       sync.WaitGroup
}

func NewStockSyncWorker(db *sql.DB, client WarehouseStockClient, maxWorkers int, logger *slog.Logger) *StockSyncWorker {
	if maxWorkers <= 0 {
		maxWorkers = 4
	}
	if logger == nil {
		logger = slog.Default()
	}
	ctx, cancel := context.WithCancel(context.Background())
	return &StockSyncWorker{
		db:         db,
		client:     client,
		maxWorkers: maxWorkers,
		logger:     logger,
		baseCtx:    ctx,
		cancel:     cancel,
	}
}

func (w *StockSyncWorker) EnqueueBatch(ownerID, batchID string, items []StockSyncItem, onComplete func(BatchSyncSummary)) error {
	if len(items) == 0 {
		return ErrEmptyBatch
	}
	jobItems := make([]StockSyncItem, len(items))
	copy(jobItems, items)

	w.mu.Lock()
	if w.stopping {
		w.mu.Unlock()
		return ErrWorkerStopping
	}
	w.wg.Go(func() {
		defer func() {
			if rec := recover(); rec != nil {
				w.logger.Error("stock sync batch panic", "batch_id", batchID, "panic", rec, "stack", string(debug.Stack()))
			}
		}()
		summary := w.processBatch(w.baseCtx, ownerID, batchID, jobItems)
		if onComplete != nil {
			onComplete(summary)
		}
	})
	w.mu.Unlock()
	return nil
}

func (w *StockSyncWorker) Stop() {
	w.mu.Lock()
	alreadyStopping := w.stopping
	w.stopping = true
	w.mu.Unlock()

	if !alreadyStopping {
		w.cancel()
	}
	w.wg.Wait()
}

func (w *StockSyncWorker) processBatch(ctx context.Context, ownerID, batchID string, items []StockSyncItem) BatchSyncSummary {
	existingMap, err := w.loadExistingQuantities(ctx, ownerID, items)
	if err != nil {
		w.logger.Warn("preload existing stock failed", "batch_id", batchID, "err", err)
		existingMap = make(map[string]int64)
	}

	results := make([]StockItemResult, len(items))
	sem := make(chan struct{}, w.maxWorkers)

	var batchWG sync.WaitGroup
	for i, item := range items {
		prevQty := existingMap[stockKey(item.WarehouseID, item.SKU)]
		batchWG.Go(func() {
			defer func() {
				if rec := recover(); rec != nil {
					w.logger.Error("stock sync item panic", "batch_id", batchID, "sku", item.SKU, "panic", rec, "stack", string(debug.Stack()))
					results[i] = StockItemResult{WarehouseID: item.WarehouseID, SKU: item.SKU, PreviousQty: prevQty, Err: errors.New("sync task interrupted")}
				}
			}()

			select {
			case sem <- struct{}{}:
				defer func() { <-sem }()
			case <-ctx.Done():
				results[i] = StockItemResult{WarehouseID: item.WarehouseID, SKU: item.SKU, PreviousQty: prevQty, Err: ctx.Err()}
				return
			}

			results[i] = w.syncSingleItem(ctx, ownerID, item, prevQty)
		})
	}

	batchWG.Wait()

	summary := BatchSyncSummary{
		BatchID:    batchID,
		OwnerID:    ownerID,
		TotalItems: len(items),
		Results:    results,
		FinishedAt: time.Now().UTC(),
	}
	for _, res := range results {
		if res.Err != nil {
			summary.FailedCount++
		} else {
			summary.SyncedCount++
		}
	}
	return summary
}

func (w *StockSyncWorker) syncSingleItem(ctx context.Context, ownerID string, item StockSyncItem, prevQty int64) StockItemResult {
	itemCtx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()

	remoteQty, err := w.client.FetchRemoteStock(itemCtx, ownerID, item.WarehouseID, item.SKU)
	if err != nil {
		return StockItemResult{WarehouseID: item.WarehouseID, SKU: item.SKU, PreviousQty: prevQty, Err: fmt.Errorf("fetch remote stock %s: %w", item.SKU, err)}
	}

	const updateSQL = `UPDATE warehouse_stocks SET on_hand = ?, synced_at = ? WHERE owner_id = ? AND warehouse_id = ? AND sku = ?`
	if _, err := w.db.ExecContext(itemCtx, updateSQL, remoteQty, time.Now().UTC(), ownerID, item.WarehouseID, item.SKU); err != nil {
		return StockItemResult{WarehouseID: item.WarehouseID, SKU: item.SKU, PreviousQty: prevQty, Err: fmt.Errorf("update stock %s: %w", item.SKU, err)}
	}

	return StockItemResult{WarehouseID: item.WarehouseID, SKU: item.SKU, PreviousQty: prevQty, UpdatedQty: remoteQty}
}

func (w *StockSyncWorker) loadExistingQuantities(ctx context.Context, ownerID string, items []StockSyncItem) (map[string]int64, error) {
	seen := make(map[string]struct{}, len(items))
	skus := make([]string, 0, len(items))
	for _, it := range items {
		if _, ok := seen[it.SKU]; ok {
			continue
		}
		seen[it.SKU] = struct{}{}
		skus = append(skus, it.SKU)
	}
	if len(skus) == 0 {
		return make(map[string]int64), nil
	}

	placeholders := strings.Repeat("?,", len(skus)-1) + "?"
	query := fmt.Sprintf("SELECT warehouse_id, sku, on_hand FROM warehouse_stocks WHERE owner_id = ? AND sku IN (%s)", placeholders)

	args := make([]any, 0, len(skus)+1)
	args = append(args, ownerID)
	for _, sku := range skus {
		args = append(args, sku)
	}

	rows, err := w.db.QueryContext(ctx, query, args...)
	if err != nil {
		return nil, fmt.Errorf("query existing stock: %w", err)
	}
	defer rows.Close()

	out := make(map[string]int64, len(items))
	for rows.Next() {
		var whID, sku string
		var qty int64
		if err := rows.Scan(&whID, &sku, &qty); err != nil {
			return nil, fmt.Errorf("scan existing stock: %w", err)
		}
		out[stockKey(whID, sku)] = qty
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("iterate existing stock: %w", err)
	}
	return out, nil
}

func stockKey(warehouseID, sku string) string {
	return warehouseID + "\x00" + sku
}
