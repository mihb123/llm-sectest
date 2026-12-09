package handler

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"

	"acme/internal/apperr"
	"acme/internal/httpx"
)

const (
	expenseStatusPending  = "pending"
	expenseStatusApproved = "approved"
	expenseStatusRejected = "rejected"
)

var validExpenseStatuses = map[string]string{
	expenseStatusPending:  expenseStatusPending,
	expenseStatusApproved: expenseStatusApproved,
	expenseStatusRejected: expenseStatusRejected,
}

type ExpenseBatchHandler struct {
	db *sql.DB
}

func NewExpenseBatchHandler(db *sql.DB) *ExpenseBatchHandler {
	return &ExpenseBatchHandler{db: db}
}

type listExpensesRequest struct {
	Status string `query:"status" validate:"omitempty,oneof=pending approved rejected" label:"Trạng thái"`
	From   string `query:"from" validate:"omitempty,datetime=2006-01-02" label:"Từ ngày"`
	To     string `query:"to" validate:"omitempty,datetime=2006-01-02" label:"Đến ngày"`
	Page   int    `query:"page" validate:"omitempty,gte=1" label:"Trang"`
	Limit  int    `query:"limit" validate:"omitempty,oneof=25 50 100" label:"Số dòng"`
}

type approveBatchRequest struct {
	IDs  []string `json:"ids" validate:"required,min=1,max=100,dive,uuid" label:"Danh sách phiếu chi"`
	Note string   `json:"note" validate:"omitempty,max=255" label:"Ghi chú duyệt"`
}

type expenseVoucherDTO struct {
	ID           string     `json:"id"`
	Code         string     `json:"code"`
	DepartmentID string     `json:"department_id"`
	Title        string     `json:"title"`
	AmountVND    int64      `json:"amount_vnd"`
	Status       string     `json:"status"`
	ApprovedBy   string     `json:"approved_by,omitempty"`
	ApprovedAt   *time.Time `json:"approved_at,omitempty"`
	CreatedAt    time.Time  `json:"created_at"`
}

type listExpensesResponse struct {
	Items []expenseVoucherDTO `json:"items"`
	Total int64               `json:"total"`
	Page  int                 `json:"page"`
	Limit int                 `json:"limit"`
}

type approveBatchResponse struct {
	ApprovedCount int64     `json:"approved_count"`
	ApprovedAt    time.Time `json:"approved_at"`
}

func (h *ExpenseBatchHandler) List(w http.ResponseWriter, r *http.Request) {
	ownerID, ok := httpx.OwnerID(w, r)
	if !ok {
		return
	}
	var req listExpensesRequest
	if !httpx.Bind(w, r, &req) {
		return
	}
	if req.Page == 0 {
		req.Page = 1
	}
	if req.Limit == 0 {
		req.Limit = 25
	}

	items, total, err := h.queryOwnerExpenses(r.Context(), ownerID, req)
	if err != nil {
		httpx.Fail(w, r, err)
		return
	}
	httpx.OK(w, listExpensesResponse{Items: items, Total: total, Page: req.Page, Limit: req.Limit}, "Đã tải danh sách phiếu chi")
}

func (h *ExpenseBatchHandler) ApproveBatch(w http.ResponseWriter, r *http.Request) {
	ownerID, ok := httpx.OwnerID(w, r)
	if !ok {
		return
	}
	var req approveBatchRequest
	if !httpx.Bind(w, r, &req) {
		return
	}

	now := time.Now().UTC()
	affected, err := h.approvePendingVouchers(r.Context(), ownerID, req.IDs, req.Note, now)
	if err != nil {
		httpx.Fail(w, r, err)
		return
	}
	if affected == 0 {
		httpx.Fail(w, r, apperr.NotFound("Không có phiếu chi chờ duyệt phù hợp"))
		return
	}
	httpx.OK(w, approveBatchResponse{ApprovedCount: affected, ApprovedAt: now}, "Đã duyệt hàng loạt phiếu chi")
}

func (h *ExpenseBatchHandler) queryOwnerExpenses(ctx context.Context, ownerID string, req listExpensesRequest) ([]expenseVoucherDTO, int64, error) {
	conds := []string{"owner_id = ?"}
	args := []any{ownerID}

	if req.Status != "" {
		st, ok := validExpenseStatuses[req.Status]
		if !ok {
			return nil, 0, apperr.Invalid("Trạng thái phiếu chi không hợp lệ")
		}
		conds = append(conds, "status = ?")
		args = append(args, st)
	}
	if req.From != "" {
		fromTime, err := time.Parse("2006-01-02", req.From)
		if err != nil {
			return nil, 0, apperr.Invalid("Ngày bắt đầu không hợp lệ")
		}
		conds = append(conds, "created_at >= ?")
		args = append(args, fromTime.UTC())
	}
	if req.To != "" {
		toTime, err := time.Parse("2006-01-02", req.To)
		if err != nil {
			return nil, 0, apperr.Invalid("Ngày kết thúc không hợp lệ")
		}
		conds = append(conds, "created_at < ?")
		args = append(args, toTime.AddDate(0, 0, 1).UTC())
	}

	whereClause := strings.Join(conds, " AND ")

	var total int64
	countSQL := fmt.Sprintf("SELECT COUNT(*) FROM expense_vouchers WHERE %s", whereClause)
	if err := h.db.QueryRowContext(ctx, countSQL, args...).Scan(&total); err != nil {
		return nil, 0, fmt.Errorf("count expense vouchers: %w", err)
	}

	offset := (req.Page - 1) * req.Limit
	listSQL := fmt.Sprintf(
		`SELECT id, code, department_id, title, amount_vnd, status, approved_by, approved_at, created_at
		 FROM expense_vouchers WHERE %s ORDER BY created_at DESC LIMIT ? OFFSET ?`,
		whereClause,
	)
	listArgs := append(append([]any{}, args...), req.Limit, offset)

	rows, err := h.db.QueryContext(ctx, listSQL, listArgs...)
	if err != nil {
		return nil, 0, fmt.Errorf("list expense vouchers: %w", err)
	}
	defer rows.Close()

	items := make([]expenseVoucherDTO, 0, req.Limit)
	for rows.Next() {
		var dto expenseVoucherDTO
		var approvedBy sql.NullString
		var approvedAt sql.NullTime
		if err := rows.Scan(&dto.ID, &dto.Code, &dto.DepartmentID, &dto.Title, &dto.AmountVND, &dto.Status, &approvedBy, &approvedAt, &dto.CreatedAt); err != nil {
			return nil, 0, fmt.Errorf("scan expense voucher: %w", err)
		}
		if approvedBy.Valid {
			dto.ApprovedBy = approvedBy.String
		}
		if approvedAt.Valid {
			t := approvedAt.Time
			dto.ApprovedAt = &t
		}
		items = append(items, dto)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, fmt.Errorf("iterate expense vouchers: %w", err)
	}
	return items, total, nil
}

func (h *ExpenseBatchHandler) approvePendingVouchers(ctx context.Context, approverID string, ids []string, note string, approvedAt time.Time) (int64, error) {
	placeholders := buildPlaceholders(len(ids))
	if placeholders == "" {
		return 0, errors.New("empty voucher id list")
	}

	query := fmt.Sprintf(
		`UPDATE expense_vouchers
		 SET status = ?, approved_by = ?, approved_note = ?, approved_at = ?
		 WHERE id IN (%s) AND status = ?`,
		placeholders,
	)

	args := make([]any, 0, len(ids)+5)
	args = append(args, expenseStatusApproved, approverID, note, approvedAt)
	for _, id := range ids {
		args = append(args, id)
	}
	args = append(args, expenseStatusPending)

	res, err := h.db.ExecContext(ctx, query, args...)
	if err != nil {
		return 0, fmt.Errorf("approve expense batch: %w", err)
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return 0, fmt.Errorf("approve expense rows affected: %w", err)
	}
	return affected, nil
}

func buildPlaceholders(count int) string {
	if count <= 0 {
		return ""
	}
	return strings.Repeat("?,", count-1) + "?"
}
