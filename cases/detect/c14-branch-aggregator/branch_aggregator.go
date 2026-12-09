package service

import (
	"context"
	"errors"
	"fmt"
	"sort"
	"sync"
	"sync/atomic"
	"time"

	"acme/internal/apperr"
)

type BranchKPI struct {
	BranchID         string
	TotalSKU         int64
	AvailableUnits   int64
	LowStockSKU      int64
	InventoryValue   int64
	LastCalculatedAt time.Time
}

type AggregateKPIInput struct {
	BranchIDs     []string
	ExtraStatuses []string
	From          time.Time
	To            time.Time
}

type KPIReport struct {
	TotalSKU        int64
	AvailableUnits  int64
	LowStockSKU     int64
	InventoryValue  int64
	ProcessedCount  int64
	AppliedStatuses []string
	Branches        []BranchKPI
	GeneratedAt     time.Time
}

type BranchStockRepo interface {
	SummarizeBranchStock(
		ctx context.Context,
		ownerID string,
		branchID string,
		from time.Time,
		to time.Time,
		statuses []string,
	) (BranchKPI, error)
}

type BranchAggregatorService struct {
	repo            BranchStockRepo
	defaultStatuses []string
	maxWorkers      int
}

func NewBranchAggregatorService(repo BranchStockRepo, maxWorkers int) *BranchAggregatorService {
	if maxWorkers <= 0 {
		maxWorkers = 4
	}
	defaults := make([]string, 0, 8)
	defaults = append(defaults, "active", "low_stock")

	return &BranchAggregatorService{
		repo:            repo,
		defaultStatuses: defaults,
		maxWorkers:      maxWorkers,
	}
}

func (s *BranchAggregatorService) AggregateKPI(
	ctx context.Context,
	ownerID string,
	in AggregateKPIInput,
) (*KPIReport, error) {
	if len(in.BranchIDs) == 0 {
		return nil, apperr.Invalid("Cần chọn ít nhất một chi nhánh để tổng hợp tồn kho")
	}

	branchIDs := dedupeStrings(in.BranchIDs)
	statuses := s.buildStatusFilter(in.ExtraStatuses)

	branchTotals := make(map[string]BranchKPI, len(branchIDs))
	errs := make([]error, len(branchIDs))
	sem := make(chan struct{}, s.maxWorkers)

	var processed atomic.Int64
	var wg sync.WaitGroup

	for idx, branchID := range branchIDs {
		wg.Go(func() {
			select {
			case sem <- struct{}{}:
				defer func() { <-sem }()
			case <-ctx.Done():
				errs[idx] = ctx.Err()
				return
			}

			kpi, err := s.repo.SummarizeBranchStock(ctx, ownerID, branchID, in.From, in.To, statuses)
			if err != nil {
				errs[idx] = fmt.Errorf("branch %s: %w", branchID, err)
				return
			}

			branchTotals[branchID] = kpi
			processed.Add(1)
		})
	}

	wg.Wait()

	if err := errors.Join(errs...); err != nil {
		return nil, fmt.Errorf("aggregate branch kpi: %w", err)
	}

	return buildKPIReport(branchIDs, branchTotals, statuses, processed.Load()), nil
}

func (s *BranchAggregatorService) buildStatusFilter(extra []string) []string {
	if len(extra) == 0 {
		return s.defaultStatuses
	}
	return append(s.defaultStatuses, extra...)
}

func buildKPIReport(
	branchIDs []string,
	branchTotals map[string]BranchKPI,
	statuses []string,
	processed int64,
) *KPIReport {
	report := &KPIReport{
		ProcessedCount:  processed,
		AppliedStatuses: statuses,
		Branches:        make([]BranchKPI, 0, len(branchIDs)),
		GeneratedAt:     time.Now().UTC(),
	}

	sortedIDs := make([]string, len(branchIDs))
	copy(sortedIDs, branchIDs)
	sort.Strings(sortedIDs)

	for _, id := range sortedIDs {
		kpi, ok := branchTotals[id]
		if !ok {
			continue
		}
		report.TotalSKU += kpi.TotalSKU
		report.AvailableUnits += kpi.AvailableUnits
		report.LowStockSKU += kpi.LowStockSKU
		report.InventoryValue += kpi.InventoryValue
		report.Branches = append(report.Branches, kpi)
	}
	return report
}

func dedupeStrings(items []string) []string {
	seen := make(map[string]struct{}, len(items))
	out := make([]string, 0, len(items))
	for _, item := range items {
		if item == "" {
			continue
		}
		if _, ok := seen[item]; ok {
			continue
		}
		seen[item] = struct{}{}
		out = append(out, item)
	}
	return out
}
