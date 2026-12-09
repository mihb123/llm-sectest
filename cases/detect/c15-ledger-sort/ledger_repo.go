package repo

import (
	"context"
	"database/sql"
	"fmt"
	"strings"
	"time"
)

var ledgerSelectCols = []string{
	"l.id",
	"l.entry_no",
	"l.entry_type",
	"l.amount",
	"l.balance_after",
	"l.reference_no",
	"l.note",
	"l.created_at",
}

var allowedLedgerSortCols = map[string]string{
	"created_at":    "l.created_at",
	"amount":        "l.amount",
	"balance_after": "l.balance_after",
	"reference_no":  "l.reference_no",
}

type LedgerEntry struct {
	ID           string
	EntryNo      string
	EntryType    string
	Amount       int64
	BalanceAfter int64
	ReferenceNo  string
	Note         string
	CreatedAt    time.Time
}

type LedgerTotals struct {
	TotalCredit int64
	TotalDebit  int64
	NetAmount   int64
}

type LedgerFilter struct {
	From      time.Time
	To        time.Time
	EntryType string `query:"entry_type" validate:"omitempty,oneof=credit debit refund adjustment"`
	Keyword   string `query:"keyword" validate:"omitempty,max=64"`
	SortCol   string `query:"sort_col" validate:"omitempty"`
	SortDir   string `query:"sort_dir" validate:"omitempty"`
	Page      int    `query:"page" validate:"omitempty,gte=1"`
	Limit     int    `query:"limit" validate:"omitempty,oneof=25 50 100"`
}

type LedgerRepo struct {
	db *sql.DB
}

func NewLedgerRepo(db *sql.DB) *LedgerRepo {
	return &LedgerRepo{db: db}
}

func (r *LedgerRepo) ListEntries(ctx context.Context, ownerID string, f LedgerFilter) ([]LedgerEntry, int64, error) {
	page := f.Page
	if page < 1 {
		page = 1
	}
	limit := f.Limit
	if limit != 25 && limit != 50 && limit != 100 {
		limit = 25
	}

	whereClause, args := buildLedgerWhere(ownerID, f)

	total, err := r.countWithWhere(ctx, whereClause, args)
	if err != nil {
		return nil, 0, err
	}
	if total == 0 {
		return make([]LedgerEntry, 0), 0, nil
	}

	orderCol, ok := allowedLedgerSortCols[f.SortCol]
	if !ok {
		orderCol = "l.created_at"
	}
	sortDir := f.SortDir
	if sortDir == "" {
		sortDir = "DESC"
	}

	selectCols := strings.Join(ledgerSelectCols, ", ")
	query := fmt.Sprintf(
		"SELECT %s FROM ledger_entries l WHERE %s ORDER BY %s %s LIMIT ? OFFSET ?",
		selectCols,
		whereClause,
		orderCol,
		sortDir,
	)

	offset := (page - 1) * limit
	queryArgs := append(append([]any{}, args...), limit, offset)

	rows, err := r.db.QueryContext(ctx, query, queryArgs...)
	if err != nil {
		return nil, 0, fmt.Errorf("list ledger entries: %w", err)
	}
	defer rows.Close()

	entries := make([]LedgerEntry, 0, limit)
	for rows.Next() {
		var e LedgerEntry
		if err := rows.Scan(
			&e.ID,
			&e.EntryNo,
			&e.EntryType,
			&e.Amount,
			&e.BalanceAfter,
			&e.ReferenceNo,
			&e.Note,
			&e.CreatedAt,
		); err != nil {
			return nil, 0, fmt.Errorf("scan ledger entry: %w", err)
		}
		entries = append(entries, e)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, fmt.Errorf("iterate ledger entries: %w", err)
	}
	return entries, total, nil
}

func (r *LedgerRepo) SumPeriodTotals(ctx context.Context, ownerID string, f LedgerFilter) (LedgerTotals, error) {
	whereClause, args := buildLedgerWhere(ownerID, f)
	query := fmt.Sprintf(
		`SELECT
			COALESCE(SUM(CASE WHEN l.amount > 0 THEN l.amount ELSE 0 END), 0),
			COALESCE(SUM(CASE WHEN l.amount < 0 THEN -l.amount ELSE 0 END), 0),
			COALESCE(SUM(l.amount), 0)
		 FROM ledger_entries l
		 WHERE %s`,
		whereClause,
	)

	var totals LedgerTotals
	if err := r.db.QueryRowContext(ctx, query, args...).Scan(
		&totals.TotalCredit,
		&totals.TotalDebit,
		&totals.NetAmount,
	); err != nil {
		return LedgerTotals{}, fmt.Errorf("sum ledger totals: %w", err)
	}
	return totals, nil
}

func (r *LedgerRepo) countWithWhere(ctx context.Context, whereClause string, args []any) (int64, error) {
	query := fmt.Sprintf("SELECT COUNT(*) FROM ledger_entries l WHERE %s", whereClause)
	var total int64
	if err := r.db.QueryRowContext(ctx, query, args...).Scan(&total); err != nil {
		return 0, fmt.Errorf("count ledger entries: %w", err)
	}
	return total, nil
}

func buildLedgerWhere(ownerID string, f LedgerFilter) (string, []any) {
	conds := []string{"l.owner_id = ?"}
	args := []any{ownerID}

	if !f.From.IsZero() {
		conds = append(conds, "l.created_at >= ?")
		args = append(args, f.From.UTC())
	}
	if !f.To.IsZero() {
		conds = append(conds, "l.created_at < ?")
		args = append(args, f.To.UTC())
	}
	if f.EntryType != "" {
		conds = append(conds, "l.entry_type = ?")
		args = append(args, f.EntryType)
	}
	if f.Keyword != "" {
		conds = append(conds, "(l.entry_no LIKE ? OR l.reference_no LIKE ?)")
		pattern := "%" + escapeLike(f.Keyword) + "%"
		args = append(args, pattern, pattern)
	}

	return strings.Join(conds, " AND "), args
}

func escapeLike(s string) string {
	r := strings.NewReplacer(`\`, `\\`, `%`, `\%`, `_`, `\_`)
	return r.Replace(s)
}
