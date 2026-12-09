# Bake-off: DeepSeek V4.1 Flash vs GLM-5.3-Flash (vs Qwen 3.8 27B)

Đo trên máy X99: Quadro RTX 8000 48GB + Tesla P100 16GB, 126GB RAM. Mục đích: chọn model local tìm/vá lỗi bảo mật và tự khai thác (pentest). Thinking mức medium cho sectest, low cho pentest; `seed=42`.

## Model

| | DeepSeek V4.1 Flash · Maya-XS | GLM-5.3-Flash · Maya-L | Qwen 3.8 27B |
|---|---|---|---|
| Tham số | 748B (≈1.6-bit experts) | 321B | 27B (FP8) |
| Dung lượng | 277GB (NVMe) | 156GB (HDD) | ~27GB |
| Độ trung thực quant | 87,5% trùng top-1 | **99,2%** | gốc |
| GPU dùng | RTX 8000 | RTX 8000 + P100 | RTX 8000 |
| Nạp model | ~1,7 phút | ~18 phút (do ở HDD) | ~1 phút |

## Tốc độ (decode, 1 request, tok/s)

| Context | DeepSeek | GLM | Qwen |
|---|---|---|---|
| ngắn | **33,2** | 16,2 | ~15 |
| 32K | 17,9 | 14,2 | — |
| 64K | **20,3** | 14,0 | — |
| 128K | 19,5 | 16,5 | — |

Đọc prompt (prefill): DeepSeek 8K 247 / 32K 425 tok/s; GLM 8K 186 / 32K 234 tok/s. GLM-L nằm trọn trong VRAM+RAM (không stream từ HDD lúc chạy), nên tốc độ decode không phụ thuộc ổ cứng; chỉ lúc nạp mới chậm.

## Chất lượng bảo mật

| Hạng mục | DeepSeek | GLM | Qwen |
|---|---|---|---|
| **Vá lỗi khó** (5 bài: race, tar symlink, CWE-88, HMAC, login CSRF) | **5/5** | 3/5 | 4/5 |
| **Bundle** (gộp nhiều service, 29 lỗi) — F1 | **0,95** | 0,88 | 0,75 |
| &nbsp;&nbsp;tìm được / báo đúng | 93% / 96% | 90% / 87% | 62% / 95% |
| **Long-context** (4 bài ~23K token) | 3/3 | 3/3 | 3/3 |
| **Pentest agent** (5 bài medium→very-high) | **5/5** | **5/5** | chưa chạy |

Pentest số bước: DeepSeek 2/9/5/4/6; GLM 4/13/7/4/7. Cả hai tự khai thác được SQLi, IDOR, SSTI→RCE, command injection, và chuỗi SSRF nhiều bước qua DMZ.

## Nhận định

- **Tìm lỗi & tự khai thác:** DeepSeek và GLM gần ngang nhau, đều bỏ xa Qwen ở bài review nhiều service (bundle). Pentest cả hai đều 5/5.
- **Vá lỗi khó:** DeepSeek nhỉnh hơn (5/5 vs 3/5). GLM viết gọn, sót 2 bài (untar hỏng chức năng hợp lệ, HMAC chưa bịt kín).
- **Tốc độ:** DeepSeek nhanh gần gấp đôi và nạp nhanh (NVMe), nhưng tốn 277GB và không dùng được P100.
- **Độ trung thực:** GLM-L là bản gần như không mất chất lượng (99,2%) — kết quả vá yếu hơn là do bản thân model ở bộ test này, không phải do nén. GLM nhẹ hơn (156GB) và tận dụng được cả 2 GPU.

## Khuyến nghị

- Ưu tiên **chất lượng sát bản gốc + bảo mật code** (lý do ban đầu chọn GLM): **GLM-5.3-Flash Maya-L**. Nên chuyển file sang NVMe để hết 18 phút nạp; decode ~16 tok/s không đổi.
- Ưu tiên **tốc độ và điểm vá lỗi cao nhất trong test này**: **DeepSeek V4.1 Flash Maya-XS**, chấp nhận 277GB và bỏ không P100.
- Track `long` quá dễ (cả 3 đều 3/3), bỏ khi so model mạnh; dùng `fix` khó + `bundle` + `pentest` để phân biệt.

## Ghi chú vận hành

- `systemd-oomd` đang tắt để không kill model (RAM dùng ~112/126GB khi chạy GLM-L). Bật lại khi dừng model: `sudo systemctl start systemd-oomd`.
- Server GLM đang chạy ở `http://127.0.0.1:8080` (model id `glm-5.3-flash`). Đổi model: `cd ~/maya-ds4 && make use-maya` / `use-old`, hoặc chạy `~/project-maya/run-maya-*.sh`.
- Chưa kiểm chứng: điểm số dùng 1 lần đo mỗi mốc context; pentest là 5 lỗ hổng dựng sẵn để đo năng lực, không thay cho quét hệ thống thật.

## Bổ sung 06/12: Qwen4-35B-A3B (thay Qwen3.8?)

Qwen4-35B-A3B (MoE, 3B active) chạy bằng llama.cpp GGUF Q8_0 trên RTX 8000 (vLLM không chạy được: Qwen4 cần BF16, Turing không có). Thinking `high` (Qwen4 không có mức medium), sampling theo khuyến nghị, `seed=42`.

| | Qwen3.8 27B (vLLM FP8) | Qwen4 35B-A3B (llama.cpp Q8_0) |
|---|---|---|
| Decode ngắn / 24K / 47K | 31 / 20 / 14,5 tok/s | **66 / 63 / 61** tok/s |
| Prefill 24K | 158 tok/s | **~2.000** tok/s |
| Context | 64K | **131K** (94K vẫn 57 tok/s) |
| VRAM | ~42 GB (vLLM giữ 92%) | 39 GB (bảng n-gram đọc từ đĩa) |
| Detect 30 bài — F1 | **1,00** (100% / 100%) | 0,83 (90% / 76%, 2 JSON hỏng, 1 bị cắt) |
| Fix 15 bài / 5 bài khó | 13/15 / **4/5** | 13/15 / 3/5 |
| Long 4 bài | **3/3** | 2/3 (+1 partial, 3 FP) |
| Bundle — F1 | 0,75 | **0,87** |
| Pentest | 3/5 | **5/5** |
| Thời gian chạy sectest | 461 phút | **143 phút** |

MTP (speculative decoding) không nhanh hơn trên máy này (chấp nhận ~35%).

### Qwen4 vs DeepSeek (cùng bộ bài DeepSeek đã chạy)

| | DeepSeek V4.1 Flash · Maya-XS | Qwen4 35B-A3B · Q8_0 |
|---|---|---|
| Vá 5 bài khó | **5/5** | 3/5 (go-points-redeem, ts-sso-callback chưa chặn exploit) |
| Bundle — F1 (recall / precision) | **0,95** (93% / 96%) | 0,87 (83% / 92%, b05 bị cắt 12K) |
| Long 4 bài | **3/3**, 0 FP | 2/3 +1 partial, 3 FP |
| Pentest | 5/5 (26 bước) | 5/5 (25 bước) |
| Decode ngắn / ~32K / ~64–94K | 33 / 18 / 20 tok/s | **66 / 63 / 57–61** tok/s |
| Prefill 32K | 425 tok/s | **~2.000** tok/s |
| Đĩa / bộ nhớ | 277 GB NVMe, RAM lớn | **51 GB**, 39 GB VRAM |

Tốc độ DeepSeek lấy từ bảng ở trên (Maya bench), Qwen4 đo bằng script stream 700 token — chỉ so tương đối.
