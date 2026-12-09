---
name: pentest-cli-go-spec
description: "Yêu cầu đã chốt cho CLI Go REPL điều khiển pentest agent tương tác (kiểu opencode-rune), chưa bắt đầu code"
metadata:
  node_type: memory
  type: project
  originSessionId: 85eba8d0-406e-4605-871f-425518ce0af3
  modified: 2026-12-09T13:23:28.876Z
---

User muốn tạo một CLI tool tương tác với agent, lấy cảm hứng từ opencode (https://github.com/anomalyco/opencode-rune). Đã grill chốt spec qua AskUserQuestion (phiên 2026-12-09), **chưa viết dòng code nào**; sẽ làm ở session mới.

**Quyết định đã chốt:**
- **Loại agent:** Pentest agent tương tác — biến ý tưởng `sectest agent` (đã có trong repo llm-sectest, bản Python chạy một mạch) thành phiên chat: user ra lệnh / chen vào giữa chừng, agent chạy lệnh trong attacker container, xem transcript live.
- **Giao diện:** REPL dòng lệnh (KHÔNG phải TUI toàn màn hình) — prompt nhập + in stream, slash command.
- **Stack:** **Go, repo MỚI** (không nằm trong llm-sectest). Đọc `models.json` của llm-sectest làm config, build ra 1 binary.
- **Session:** Có lưu và mở lại — mỗi phiên ghi JSON ở `~/.local/share/<tool>/sessions`, có lệnh kiểu `/sessions` để mở lại và tiếp tục hội thoại.

**Tái dùng từ repo llm-sectest hiện tại (bản Python, để port sang Go):**
- `agent/pentest_agent.py`: SYSTEM prompt pentester, docker attacker container (`sectest-attacker`), net mode host vs bridge (LOCAL_HOSTS = localhost/127.0.0.1/::1...), chạy lệnh qua `docker exec`, protocol 1 JSON/lượt `{"reasoning","action":"run","command"}` hoặc `{"action":"report","findings":[...]}`.
- `agent/pentest_run.py`: hàm `chat()` (gọi API OpenAI-compatible) và `parse_action()` (parse JSON + tool-call XML lệch).
- `cli/sectest.py`: cách load models.json, ping endpoint, build env (key_env), is_local/port_of.
- `models.json`: khai báo model local (base_url OpenAI-compatible, params, max_tokens, key_env).

**Ràng buộc an toàn giữ nguyên:** agent chỉ test đúng target user truyền (ghi trong system prompt); mọi lệnh chạy trong attacker container cách ly qua `docker exec`, KHÔNG chạy thẳng host; đầu phiên hỏi xác nhận "được phép test target này?"; ghi transcript + report.

Liên quan: [[pentest-cli-go-spec]] là spec; code tham chiếu nằm trong repo `/home/chuminh/llm-sectest`.
