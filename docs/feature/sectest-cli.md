# CLI `sectest` & agent black-box

## Mục tiêu

`cli/sectest.py` (symlink `~/bin/sectest`) là vỏ bọc tiện dụng quanh harness pentest: chọn model, kiểm endpoint, nạp key từ env-file (không lưu secret), chạy và xem báo cáo. Kèm chế độ **agent black-box** tấn công app thật đang chạy của bạn.

## Phạm vi hiện tại

| Lệnh | Việc |
|---|---|
| `sectest` / `menu` | Menu tương tác: chọn model + bài rồi chạy |
| `config [show\|set K V]` | Xem/sửa `~/.config/sectest/config.json` (model, deadline, timeout, cases, env_file) |
| `models [add]` | Liệt kê model + ping endpoint; `add` thêm model vào `models.json` (tự backup) |
| `cases` | Liệt kê bài pentest active |
| `run` | Gọi `agent/pentest_run.py` (lấy default từ config khi thiếu arg) |
| `agent --target URL` | Pentest black-box app thật → `agent/pentest_agent.py` |
| `validate` | `pentest_run.py --validate` (dựng Docker, chậm) |
| `report MODELS...` | Ghi `results/PENTEST.md` |
| `results` | In bảng kết quả `results/<model>/pentest/` |
| `gpu {maya\|qwen4}` | Đổi GPU giữa 2 model local qua systemd |

## Code map

| Phần | Hàm | Việc |
|---|---|---|
| Config | `load_config`, `save_config`, `DEFAULT_CONFIG` | `~/.config/sectest/config.json`, chỉ TÊN biến/đường dẫn |
| Key | `parse_env_file`, `build_child_env` | Nạp env-file → môi trường tiến trình con; cảnh báo nếu thiếu `key_env` |
| Endpoint | `ping`, `port_of`, `is_local`, `SVC_HINT` | Kiểm `/v1/models`, gợi ý khởi động service local |
| Chạy | `_run_pentest`, `_run_agent` | Dựng argv rồi `subprocess.run` vào `agent/*.py` với cwd=repo |

## Agent black-box (`sectest agent`)

```bash
sectest agent --target http://127.0.0.1:8765 [--model X] [--scope "..."] \
              [--deadline 1800] [--timeout 600] [--max-turns 40] [--dry]
```

- Target do bạn truyền; agent **chỉ** test target đó (ràng buộc trong system prompt `pentest_agent.py`).
- Mỗi lệnh chạy trong attacker container cách ly (`sectest-attacker`), qua `docker exec` — không chạy thẳng trên host. Target local (`localhost`/`127.0.0.1`/`::1`) → `--network host`; còn lại → `bridge`.
- Protocol 1 JSON/lượt: `{"action":"run","command":...}` hoặc `{"action":"report","findings":[...]}`. Transcript in LIVE.
- Đầu phiên hỏi xác nhận "Bạn được phép test target này?"; kết thúc khi `report` / hết deadline / hết max-turns.
- `--dry` in kế hoạch (network mode, lệnh docker, system prompt) mà không dựng container / gọi model.

## Dữ liệu & API

- Config: `~/.config/sectest/config.json` (ngoài repo). Env-file chỉ chứa **tên→giá trị** biến môi trường do bạn trỏ tới; CLI không ghi secret vào repo.
- Kết quả agent black-box: `results/agent/<target-slug>-<time>/{transcript.json,report.md}`.

## Quy tắc & lưu ý

- `results/agent/` **không commit** (xem `.gitignore`): báo cáo có thể chứa lỗ hổng của app thật.
- Chỉ test target bạn được phép; agent tự khai thác, chạy lệnh thật trong container.
- Cần ảnh `sectest-attacker`; thiếu thì CLI in lệnh build.

## Còn để lại

- `gpu` gắn với systemd service cục bộ (`maya-ds4.service`, `llama-qwen4.service`) — chỉ dùng được trên máy benchmark gốc.
