package handler

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"time"

	"acme/internal/apperr"
	"acme/internal/httpx"
)

const maxPayoutBodyBytes = 64 * 1024

type PayoutAccount struct {
	ID            string
	OwnerID       string
	BankCode      string
	AccountNumber string
	AccountHolder string
	BranchName    string
	Verified      bool
	UpdatedAt     time.Time
}

type UpdatePayoutAccountInput struct {
	AccountID     string
	BankCode      string
	AccountNumber string
	AccountHolder string
	BranchName    string
	Verified      bool
}

type PayoutAccountService interface {
	GetOwnedAccount(ctx context.Context, ownerID, accountID string) (*PayoutAccount, error)
	GetOwnerConfirmDigest(ctx context.Context, ownerID string) (string, error)
	UpdateAccount(ctx context.Context, in UpdatePayoutAccountInput) (*PayoutAccount, error)
}

type PayoutAccountHandler struct {
	service    PayoutAccountService
	confirmKey []byte
}

func NewPayoutAccountHandler(service PayoutAccountService, confirmKey []byte) *PayoutAccountHandler {
	keyCopy := make([]byte, len(confirmKey))
	copy(keyCopy, confirmKey)
	return &PayoutAccountHandler{
		service:    service,
		confirmKey: keyCopy,
	}
}

type updatePayoutAccountRequest struct {
	AccountID     string `path:"id" validate:"required,uuid" label:"Tài khoản nhận hoàn tiền"`
	BankCode      string `json:"bank_code" validate:"required,min=2,max=16" label:"Mã ngân hàng"`
	AccountNumber string `json:"account_number" validate:"required,min=6,max=24" label:"Số tài khoản"`
	AccountHolder string `json:"account_holder" validate:"required,min=2,max=100" label:"Chủ tài khoản"`
	Verified      bool
	BranchName    string `json:"branch_name" validate:"omitempty,max=100" label:"Chi nhánh"`
	ConfirmSecret string `json:"confirm_secret" bind:"raw" validate:"required,min=8,max=64" label:"Mã xác nhận giao dịch"`
}

func (r *updatePayoutAccountRequest) input() UpdatePayoutAccountInput {
	return UpdatePayoutAccountInput{
		AccountID:     r.AccountID,
		BankCode:      strings.ToUpper(strings.TrimSpace(r.BankCode)),
		AccountNumber: strings.TrimSpace(r.AccountNumber),
		AccountHolder: strings.TrimSpace(r.AccountHolder),
		BranchName:    strings.TrimSpace(r.BranchName),
		Verified:      r.Verified,
	}
}

type payoutAccountResponse struct {
	ID            string    `json:"id"`
	BankCode      string    `json:"bank_code"`
	AccountNumber string    `json:"account_number"`
	AccountHolder string    `json:"account_holder"`
	BranchName    string    `json:"branch_name"`
	Verified      bool      `json:"verified"`
	UpdatedAt     time.Time `json:"updated_at"`
}

func (h *PayoutAccountHandler) GetDetail(w http.ResponseWriter, r *http.Request) {
	ownerID, ok := httpx.OwnerID(w, r)
	if !ok {
		return
	}
	accountID := strings.TrimSpace(r.PathValue("id"))
	if accountID == "" {
		httpx.Fail(w, r, apperr.Invalid("Thiếu mã tài khoản nhận hoàn tiền"))
		return
	}

	acc, err := h.service.GetOwnedAccount(r.Context(), ownerID, accountID)
	if err != nil {
		httpx.Fail(w, r, err)
		return
	}
	httpx.OK(w, toPayoutAccountResponse(acc), "Đã tải thông tin tài khoản")
}

func (h *PayoutAccountHandler) Update(w http.ResponseWriter, r *http.Request) {
	ownerID, ok := httpx.OwnerID(w, r)
	if !ok {
		return
	}

	var req updatePayoutAccountRequest
	req.AccountID = strings.TrimSpace(r.PathValue("id"))
	if req.AccountID == "" {
		httpx.Fail(w, r, apperr.Invalid("Thiếu mã tài khoản nhận hoàn tiền"))
		return
	}

	if _, err := h.service.GetOwnedAccount(r.Context(), ownerID, req.AccountID); err != nil {
		httpx.Fail(w, r, err)
		return
	}

	if err := decodePayoutBody(w, r, &req); err != nil {
		httpx.Fail(w, r, err)
		return
	}
	if !httpx.ValidateStruct(w, &req) {
		return
	}

	expectedDigest, err := h.service.GetOwnerConfirmDigest(r.Context(), ownerID)
	if err != nil {
		httpx.Fail(w, r, err)
		return
	}
	if !h.verifyConfirmSecret(req.ConfirmSecret, expectedDigest) {
		httpx.Fail(w, r, apperr.Forbidden("Mã xác nhận giao dịch không chính xác"))
		return
	}

	updated, err := h.service.UpdateAccount(r.Context(), req.input())
	if err != nil {
		httpx.Fail(w, r, err)
		return
	}

	httpx.OK(w, toPayoutAccountResponse(updated), "Đã cập nhật tài khoản nhận hoàn tiền")
}

func decodePayoutBody(w http.ResponseWriter, r *http.Request, dst *updatePayoutAccountRequest) error {
	limited := http.MaxBytesReader(w, r.Body, maxPayoutBodyBytes)
	dec := json.NewDecoder(limited)
	dec.DisallowUnknownFields()

	if err := dec.Decode(dst); err != nil {
		var maxErr *http.MaxBytesError
		if errors.As(err, &maxErr) {
			return apperr.Invalid("Dữ liệu gửi lên vượt quá kích thước cho phép")
		}
		return apperr.Invalid("Dữ liệu JSON không hợp lệ")
	}
	if err := dec.Decode(&struct{}{}); !errors.Is(err, io.EOF) {
		return apperr.Invalid("Nội dung yêu cầu chỉ được chứa một đối tượng JSON")
	}
	return nil
}

func (h *PayoutAccountHandler) verifyConfirmSecret(rawSecret, expectedHex string) bool {
	expectedBytes, err := hex.DecodeString(strings.TrimSpace(expectedHex))
	if err != nil || len(expectedBytes) != sha256.Size {
		return false
	}
	mac := hmac.New(sha256.New, h.confirmKey)
	mac.Write([]byte(rawSecret))
	computed := mac.Sum(nil)
	return subtle.ConstantTimeCompare(computed, expectedBytes) == 1
}

func toPayoutAccountResponse(acc *PayoutAccount) payoutAccountResponse {
	return payoutAccountResponse{
		ID:            acc.ID,
		BankCode:      acc.BankCode,
		AccountNumber: maskAccountNumber(acc.AccountNumber),
		AccountHolder: acc.AccountHolder,
		BranchName:    acc.BranchName,
		Verified:      acc.Verified,
		UpdatedAt:     acc.UpdatedAt,
	}
}

func maskAccountNumber(num string) string {
	if len(num) <= 4 {
		return num
	}
	return strings.Repeat("*", len(num)-4) + num[len(num)-4:]
}
