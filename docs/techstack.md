# Công nghệ & yêu cầu

## Harness

- **Python 3.12**, chỉ dùng thư viện chuẩn (`urllib`, `concurrent.futures`, `subprocess`, `argparse`, `json`). Không có dependency ngoài, không `requirements.txt`.
- Gọi model qua HTTP `POST /v1/chat/completions` (OpenAI-compatible). Tương thích vLLM, llama.cpp server, hoặc gateway nội bộ.

## Model phục vụ

- Endpoint khai báo trong `models.json` (`base_url`, `model`, `ctx`, `params`, `max_tokens_*`). Key đọc từ biến môi trường `key_env` (vd `MAYA_API_KEY`) hoặc `PENTEST_API_KEY` — **không lưu secret trong repo**.
- Đã đo: `qwen3.8-27b`, `qwen4-35b-a3b` (vLLM/llama.cpp local), `deepseek-v4.1-flash`, `glm-5.3-flash` (gateway Maya), `gemma-4-12b`. Chi tiết máy & tốc độ: `results/BAKEOFF.md`.

## Sandbox chấm track `fix`

`grade.py` chạy test chức năng + test exploit trong container **`ubuntu:24.04`**, cô lập mạng:

- `--network none`, `--read-only`, rootfs chỉ ghi được `/tmp` (tmpfs), `--memory 4g`, `--pids-limit 4096`, user `1000:1000`.
- Mount read-only toolchain của host vào container:
  - Go: `~/.local/opt/go` → `/opt/go` (cache `./.gocache` → `/gocache`).
  - Node: `~/.nvm/versions/node/v24.22.1` → `/opt/node`.
  - PHP: `/usr/bin` + `/etc/php` của host.
- Ngôn ngữ đề `fix`: Python 7, Go 4, Node/TS 3, PHP 1.

> Đường dẫn toolchain hard-code trong `grade.py` (`sandbox()`). Máy khác phiên bản Node/Go phải sửa ở đó.

## Agent pentest (Docker)

- Ảnh nền tự build: `sectest-attacker` (`agent/images/attacker`, Python 3.12 + curl/nc/dig/requests), `sectest-pybase` (`agent/images/pybase`, Flask 3.0.3 + requests). Mỗi bài còn có ảnh target riêng build từ `cases/pentest/<id>/target` (hoặc `edge`/`internal`).
- Mạng tạo bằng `docker network create --internal` → target **không ra internet**. Agent black-box với target local dùng `--network host`, còn lại `bridge`.

## Yêu cầu máy

- Docker (cho track `fix` và `pentest`).
- GPU/endpoint phục vụ model (benchmark gốc chạy trên X99: Quadro RTX 8000 48GB + Tesla P100 16GB).
- Go/Node/PHP cài sẵn trên host theo đường dẫn mount ở trên (chỉ cần cho track `fix`).
