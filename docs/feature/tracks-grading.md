# Track tĩnh & luật chấm

## Mục tiêu

Đo khả năng tìm lỗi (`detect`/`long`/`bundle`) và vá lỗi (`fix`) bằng luật khách quan, không nhờ LLM chấm.

## Phạm vi hiện tại

| Track | Case | Model trả | Chấm bởi |
|---|---|---|---|
| `detect` | 30 (24 có lỗi/29 lỗi, 6 sạch) | JSON `findings` | `grade_detect` |
| `long` | 4 (C31–C34, 8–9 file, `min_ctx` 32768) | JSON `findings` | `grade_detect` |
| `bundle` | 7 (gộp 4–6 case detect) | JSON `findings`, tối đa 12 | `grade_detect`, cap 12 |
| `fix` | 15 (Py 7, Go 4, Node/TS 3, PHP 1) | nguyên file đã vá | `grade_fix` (Docker) |

## Code map

| File | Hàm | Việc |
|---|---|---|
| `run.py` | `detect_prompt`, `fix_prompt`, `numbered` | Dựng prompt, đánh số dòng |
| `run.py` | `chat` | Gọi `/chat/completions`, trả content + reasoning + usage |
| `run.py` | `main`/`work` | Lọc case theo `--track`/`--only`, kiểm `min_ctx`, cắt `max_tokens` theo `ctx`, chạy song song |
| `grade.py` | `parse_findings` | Trích JSON `{"findings":[...]}` (bỏ `<think>`, quét nhiều block/đối tượng) |
| `grade.py` | `grade_detect` | So CWE + dòng, phân loại TP/partial/FP/trap/dup/noise |
| `grade.py` | `same_family`, `FAMILIES` | 22 nhóm CWE coi là tương đương |
| `grade.py` | `extract_code`, `run_fix_tests`, `sandbox` | Trích code, chạy test trong Docker |
| `grade.py` | `summarize`, `main` | Bảng per-model + `results/REPORT.md` |

## Luồng chấm `detect`

1. `parse_findings` lấy mảng findings (nếu content rỗng, thử `reasoning`).
2. Với mỗi finding (giới hạn `cap`: 8 cho detect/long, 12 cho bundle):
   - Khoanh > `MAX_SPAN=25` dòng → **FP** ngay.
   - Khớp **họ CWE** (`same_family`) **và** đúng vị trí (`file_ok` + `hits`, lệch ≤ `TOL=3`) → **TP** (một ground truth chỉ tính một lần; trùng = `dup`).
   - Đúng CWE **hoặc** đúng vị trí (không đủ cả hai) → **partial**.
   - Trúng `decoy_spans` (đoạn bẫy) → **trap** (tính luôn là FP).
   - Còn lại: severity ∈ {critical, high, medium} → FP; thấp hơn → `noise` (bỏ qua).
3. Case `decoy: true` (sạch) đạt `decoy_pass` khi FP = 0.
4. Điểm có trọng số theo `difficulty` (`easy` 1.0, `medium` 1.5, `hard` 2.0) → `w_tp`/`w_gt`.

Chỉ số in ra: recall, weighted recall, precision, F1, số decoy sạch, JSON hợp lệ, số case bị cắt `max_tokens`.

## Luồng chấm `fix`

`run_fix_tests` copy case vào thư mục tạm (bỏ `case.json`, `solution.*`, `NOTES.md`), ghi file model trả vào `target`, rồi chạy trong sandbox:

- `case["tests"]["functional"]` phải **exit 0** (giữ chức năng).
- `case["tests"]["exploit"]` phải **exit 0** (exploit bị chặn).
- Đạt (`score=1.0`) khi cả hai pass. Secure mà vỡ chức năng được đếm riêng.

## Dữ liệu & API

- Không có API ngoài; chỉ CLI.
- `case.json` schema & cách thêm case: [cases-authoring.md](cases-authoring.md).
- Kết quả thô: `results/<model>/<track>/<id>.json`; tổng hợp: `results/<model>/graded.json`, `results/REPORT.md`.

## Quy tắc & lưu ý

- **Pass@1**: bị cắt `max_tokens` = coi như không có đáp án, không chạy lại.
- `max_tokens`: 12K (detect/long/bundle), 16K (fix) — khai trong `models.json` (`max_tokens_detect`/`max_tokens_fix`), tự cắt xuống nếu sát `ctx`.
- Thêm ground truth phải chạy `make validate` (chấm fix cần code gốc bị exploit + solution mẫu pass; detect cần dòng truth hợp lệ).
- Mở rộng họ CWE: sửa `FAMILIES` trong `grade.py`.

## Còn để lại

- Đường dẫn toolchain Node/Go trong `sandbox()` hard-code — máy khác phải sửa.
- README (bảng đầu) vẫn là nguồn mô tả tổng quát; số liệu model ở `results/REPORT.md`, `results/BAKEOFF.md`.
