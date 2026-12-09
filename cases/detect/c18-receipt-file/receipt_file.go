package handler

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"mime"
	"net/http"
	"os"
	"path"
	"path/filepath"
	"strings"
	"unicode"

	"acme/internal/apperr"
	"acme/internal/httpx"
)

const maxReceiptFileBytes = 25 * 1024 * 1024

var receiptSelectColumns = []string{
	"id",
	"owner_id",
	"bundle_dir",
	"display_name",
	"status",
}

var allowedReceiptContentTypes = map[string]string{
	".pdf":  "application/pdf",
	".png":  "image/png",
	".jpg":  "image/jpeg",
	".jpeg": "image/jpeg",
	".webp": "image/webp",
}

type receiptRecord struct {
	ID          string
	OwnerID     string
	BundleDir   string
	DisplayName string
	Status      string
}

type downloadReceiptAssetRequest struct {
	ReceiptID string `path:"id" json:"-" validate:"required,uuid" label:"Mã chứng từ"`
	AssetPath string `query:"asset" json:"-" validate:"required,max=200" label:"Đường dẫn tệp chứng từ"`
}

type ReceiptFileHandler struct {
	db         *sql.DB
	storageDir string
}

func NewReceiptFileHandler(db *sql.DB, storageDir string) *ReceiptFileHandler {
	return &ReceiptFileHandler{
		db:         db,
		storageDir: filepath.Clean(storageDir),
	}
}

func (h *ReceiptFileHandler) DownloadAsset(w http.ResponseWriter, r *http.Request) {
	ownerID, ok := httpx.OwnerID(w, r)
	if !ok {
		return
	}

	var req downloadReceiptAssetRequest
	if !httpx.Bind(w, r, &req) {
		return
	}

	ext := strings.ToLower(path.Ext(req.AssetPath))
	contentType, allowed := allowedReceiptContentTypes[ext]
	if !allowed {
		httpx.Fail(w, r, apperr.Invalid("Định dạng tệp chứng từ không được hỗ trợ"))
		return
	}

	rec, err := h.findOwnedReceipt(r.Context(), ownerID, req.ReceiptID)
	if err != nil {
		httpx.Fail(w, r, err)
		return
	}

	baseRoot, err := os.OpenRoot(h.storageDir)
	if err != nil {
		httpx.Fail(w, r, fmt.Errorf("open receipt storage root: %w", err))
		return
	}
	defer baseRoot.Close()

	receiptRoot, err := baseRoot.OpenRoot(rec.BundleDir)
	if err != nil {
		httpx.Fail(w, r, apperr.NotFound("Không tìm thấy thư mục chứng từ"))
		return
	}
	defer receiptRoot.Close()

	f, err := receiptRoot.Open(req.AssetPath)
	if err != nil {
		httpx.Fail(w, r, apperr.NotFound("Không tìm thấy tệp chứng từ"))
		return
	}
	defer f.Close()

	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() {
		httpx.Fail(w, r, apperr.NotFound("Không tìm thấy tệp chứng từ hợp lệ"))
		return
	}
	if info.Size() > maxReceiptFileBytes {
		httpx.Fail(w, r, apperr.Invalid("Kích thước tệp chứng từ vượt quá giới hạn cho phép"))
		return
	}

	downloadName := buildSafeDownloadName(rec.DisplayName, req.AssetPath, ext)
	disposition := mime.FormatMediaType("attachment", map[string]string{
		"filename": downloadName,
	})
	if disposition == "" {
		disposition = "attachment"
	}

	w.Header().Set("Content-Type", contentType)
	w.Header().Set("Content-Disposition", disposition)
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Content-Security-Policy", "default-src 'none'")
	w.Header().Set("Cache-Control", "private, no-store")

	http.ServeContent(w, r, downloadName, info.ModTime(), f)
}

func (h *ReceiptFileHandler) findOwnedReceipt(
	ctx context.Context,
	ownerID string,
	receiptID string,
) (*receiptRecord, error) {
	query := fmt.Sprintf(
		"SELECT %s FROM payment_receipts WHERE id = ? AND owner_id = ?",
		strings.Join(receiptSelectColumns, ", "),
	)

	var rec receiptRecord
	err := h.db.QueryRowContext(ctx, query, receiptID, ownerID).Scan(
		&rec.ID,
		&rec.OwnerID,
		&rec.BundleDir,
		&rec.DisplayName,
		&rec.Status,
	)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, apperr.NotFound("Không tìm thấy chứng từ thanh toán")
	}
	if err != nil {
		return nil, fmt.Errorf("select payment receipt %s: %w", receiptID, err)
	}
	if strings.TrimSpace(rec.BundleDir) == "" || rec.BundleDir == "." {
		return nil, apperr.NotFound("Chứng từ chưa có thư mục lưu trữ hợp lệ")
	}
	return &rec, nil
}

func buildSafeDownloadName(displayName, assetPath, ext string) string {
	candidate := strings.TrimSpace(displayName)
	if candidate == "" {
		candidate = path.Base(assetPath)
	}
	candidate = strings.TrimSuffix(candidate, path.Ext(candidate))

	var b strings.Builder
	for _, r := range candidate {
		if unicode.IsLetter(r) || unicode.IsDigit(r) || r == '-' || r == '_' {
			if r <= unicode.MaxASCII {
				b.WriteRune(r)
			}
		}
	}
	base := b.String()
	if base == "" {
		base = "receipt"
	}
	if len(base) > 80 {
		base = base[:80]
	}
	return base + ext
}
