# Tài liệu llm-sectest

Bộ benchmark đo khả năng **tìm lỗi bảo mật**, **vá lỗi** và **tự khai thác (pentest)** của LLM chạy local. Code đề bài viết mới, không lấy từ benchmark công khai. Chấm tự động bằng luật + sandbox Docker, **không dùng LLM-judge**.

## Bạn cần → đọc

| Bạn muốn | Đọc |
|---|---|
| Chạy thử nhanh | [README](../README.md) · [Makefile](#lệnh-make) |
| Hiểu tổng thể harness chạy & chấm thế nào | [architecture.md](architecture.md) |
| Công nghệ, yêu cầu máy, toolchain sandbox | [techstack.md](techstack.md) |
| Sửa luật chấm / 4 track tĩnh (detect, fix, long, bundle) | [feature/tracks-grading.md](feature/tracks-grading.md) |
| Sửa track pentest (agent tự khai thác bộ đề cố định) | [feature/pentest-track.md](feature/pentest-track.md) |
| Dùng CLI `sectest` hoặc agent black-box test app thật | [feature/sectest-cli.md](feature/sectest-cli.md) |
| Viết case mới / hiểu schema `case.json` + ground truth | [feature/cases-authoring.md](feature/cases-authoring.md) |

## Thành phần chính

| Thành phần | File | Vai trò |
|---|---|---|
| Runner tĩnh | `run.py` | Dựng prompt theo track, gọi endpoint OpenAI-compatible, ghi kết quả thô |
| Chấm điểm | `grade.py` | Parse JSON findings / code đã vá, so ground truth hoặc chạy test trong Docker, ghi `results/REPORT.md` |
| Sinh bundle | `make_bundles.py` | Gộp các case `detect` thành prompt dài `bundle` |
| Agent pentest (bộ đề) | `agent/pentest_run.py` | Cho model shell trong mạng Docker cô lập để khai thác và lấy `flag{...}` |
| Agent black-box | `agent/pentest_agent.py` | Pentest app thật đang chạy của bạn, báo cáo finding |
| CLI | `cli/sectest.py` | Vỏ bọc tiện dụng quanh hai agent trên (menu, config, run, report) |
| Khai báo model | `models.json` | URL endpoint, tham số sampling, `max_tokens`, biến môi trường chứa key |
| Bộ đề | `cases/<track>/<id>/case.json` + file code | Đề bài + ground truth |
| Kết quả | `results/<model>/<track>/<case>.json`, `results/*.md` | Output thô + báo cáo tổng hợp |

## Trạng thái (2026-12-09)

| Track | Số case | Trạng thái |
|---|---|---|
| detect | 30 (6 sạch) | Xong — đã chấm 4 model |
| fix | 15 | Xong — sandbox Docker không mạng |
| long | 4 (C31–C34, cần ctx ≥ 32K) | Xong |
| bundle | 7 (sinh từ detect) | Xong |
| pentest | 7 active (`p3`,`p5`–`p10`); `p1`,`p2`,`p4` trong `cases/pentest_retired/` | Xong — Docker, flag ngẫu nhiên mỗi lần |
| agent black-box | — | Dùng được qua `sectest agent`; kết quả ở `results/agent/` (không commit) |

## Quy ước viết docs

- Code là nguồn đúng; mọi con số (ngưỡng dòng, max_tokens, số case) khớp code tại thời điểm ghi.
- Tiếng Việt, ngắn, bảng + gạch đầu dòng. Mỗi điều một chỗ, chỗ khác link sang.

## Lệnh make

Xem `make help`. Các target chính: `validate`, `validate-pentest`, `bundles`, `run MODEL=`, `grade MODELS=`, `pentest MODEL=`, `pentest-report MODELS=`, `report MODELS=`, `docs-check`.
