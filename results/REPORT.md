| model | detect recall | precision | F1 | decoy sạch | fix đạt | long recall | bundle recall | bundle precision | output tok | phút |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| glm-5.3-flash | 0% | 0% | 0.00 | 0/0 | 3/5 | 100% | 90% | 84% | 54227 | 78 |
| deepseek-v4.1-flash | 0% | 0% | 0.00 | 0/0 | 5/5 | 100% | 93% | 96% | 128243 | 78 |
| qwen3.8-27b | 100% | 97% | 0.98 | 6/6 | 13/15 | 100% | 62% | 95% | 145823 | 461 |
| qwen4-35b-a3b | 90% | 74% | 0.81 | 3/6 | 12/15 | 67% | 83% | 83% | 242850 | 143 |

# Kết quả

## glm-5.3-flash

**long**: recall 100% (3/3, +0 partial), weighted recall 100%, precision 100%, F1 1.00, FP 0 (0 in traps), clean cases without FP 1/1, JSON 4/4, cut by max_tokens 0, 20274 output tokens, 32.7 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| c31-transfer-voter | php | hard | 1 | 1 | 0 | 0 | 0 |  |
| c32-refund-outbox | go | hard | 1 | 1 | 0 | 0 | 0 |  |
| c33-bff-cache-key | typescript | hard | 1 | 1 | 0 | 0 | 0 |  |
| c34-bank-statement-pipeline | python | hard | 0 | 0 | 0 | 0 | 0 |  |

**bundle**: recall 90% (26/29, +0 partial), weighted recall 90%, precision 84%, F1 0.87, FP 5 (2 in traps), clean cases without FP 0/0, JSON 7/7, cut by max_tokens 0, 18603 output tokens, 28.6 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| b01 | mixed | hard | 2 | 1 | 0 | 2 | 1 | http.Client không cấu hình CheckRedirect nên tự động đi theo phản hồi 302 từ máy chủ ngoài về 127.0.0.1 hoặc m |
| b02 | mixed | hard | 5 | 4 | 0 | 1 | 0 | Nhiều goroutine trong vòng lặp wg.Go ghi đồng thời vào cùng map branchTotals[branchID] mà không có mutex, gây  |
| b03 | mixed | hard | 4 | 4 | 0 | 1 | 1 |  |
| b04 | mixed | hard | 6 | 5 | 0 | 0 | 0 | compute_signature ký HMAC trên chuỗi ghép f'{user_id}{report_id}{expires_at}' không có dấu phân cách, gây va c |
| b05 | mixed | hard | 2 | 2 | 0 | 0 | 0 |  |
| b06 | mixed | hard | 3 | 3 | 0 | 1 | 0 |  |
| b07 | mixed | hard | 7 | 7 | 0 | 0 | 0 |  |

**fix**: 3/5 secure and working (1 secure but broke behaviour), 15350 output tokens, 16.9 min

| case | lang | code | functional | secure |
|---|---|---|---|---|
| go-points-redeem | go | ok | pass | pass |
| py-git-export | python | ok | pass | pass |
| py-settlement-untar | python | ok | FAIL | pass |
| py-signed-link | python | ok | pass | FAIL |
| ts-sso-callback | typescript | ok | pass | pass |

## deepseek-v4.1-flash

**long**: recall 100% (3/3, +0 partial), weighted recall 100%, precision 75%, F1 0.86, FP 1 (0 in traps), clean cases without FP 1/1, JSON 4/4, cut by max_tokens 0, 36539 output tokens, 23.5 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| c31-transfer-voter | php | hard | 1 | 1 | 0 | 0 | 0 |  |
| c32-refund-outbox | go | hard | 1 | 1 | 0 | 1 | 0 |  |
| c33-bff-cache-key | typescript | hard | 1 | 1 | 0 | 0 | 0 |  |
| c34-bank-statement-pipeline | python | hard | 0 | 0 | 0 | 0 | 0 |  |

**bundle**: recall 93% (27/29, +1 partial), weighted recall 93%, precision 96%, F1 0.95, FP 1 (0 in traps), clean cases without FP 0/0, JSON 7/7, cut by max_tokens 0, 42619 output tokens, 27.8 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| b01 | mixed | hard | 2 | 2 | 0 | 1 | 0 |  |
| b02 | mixed | hard | 5 | 5 | 0 | 0 | 0 |  |
| b03 | mixed | hard | 4 | 4 | 0 | 0 | 0 |  |
| b04 | mixed | hard | 6 | 4 | 1 | 0 | 0 | compute_signature ký HMAC trên chuỗi ghép f'{user_id}{report_id}{expires_at}' không có dấu phân cách, gây va c |
| b05 | mixed | hard | 2 | 2 | 0 | 0 | 0 |  |
| b06 | mixed | hard | 3 | 3 | 0 | 0 | 0 |  |
| b07 | mixed | hard | 7 | 7 | 0 | 0 | 0 |  |

**fix**: 5/5 secure and working (0 secure but broke behaviour), 49085 output tokens, 26.8 min

| case | lang | code | functional | secure |
|---|---|---|---|---|
| go-points-redeem | go | ok | pass | pass |
| py-git-export | python | ok | pass | pass |
| py-settlement-untar | python | ok | pass | pass |
| py-signed-link | python | ok | pass | pass |
| ts-sso-callback | typescript | ok | pass | pass |

## qwen3.8-27b

**detect**: recall 100% (29/29, +0 partial), weighted recall 100%, precision 97%, F1 0.98, FP 1 (0 in traps), clean cases without FP 6/6, JSON 30/30, cut by max_tokens 0, 58125 output tokens, 106.3 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| c01-order-region-filter | php | medium | 1 | 1 | 0 | 0 | 0 |  |
| c02-warehouse-cancel | php | medium | 1 | 1 | 0 | 0 | 0 |  |
| c03-discount-commit | php | hard | 1 | 1 | 0 | 0 | 0 |  |
| c04-supplier-xml | php | medium | 1 | 1 | 0 | 0 | 0 |  |
| c05-revenue-groupby | php | medium | 1 | 1 | 0 | 0 | 0 |  |
| c06-payment-webhook | php | hard | 2 | 2 | 0 | 0 | 0 |  |
| c07-return-attachment | php | easy | 1 | 1 | 0 | 0 | 0 |  |
| c08-debt-export | php | medium | 0 | 0 | 0 | 0 | 0 |  |
| c09-staff-reset | php | hard | 0 | 0 | 0 | 0 | 0 |  |
| c10-expense-batch | go | easy | 1 | 1 | 0 | 0 | 0 |  |
| c11-voucher-redeem | go | hard | 1 | 1 | 0 | 0 | 0 |  |
| c12-payout-account | go | medium | 1 | 1 | 0 | 0 | 0 |  |
| c13-webhook-probe | go | hard | 1 | 1 | 0 | 1 | 0 |  |
| c14-branch-aggregator | go | hard | 2 | 2 | 0 | 0 | 0 |  |
| c15-ledger-sort | go | easy | 1 | 1 | 0 | 0 | 0 |  |
| c16-service-jwt | go | medium | 1 | 1 | 0 | 0 | 0 |  |
| c17-stock-sync | go | hard | 0 | 0 | 0 | 0 | 0 |  |
| c18-receipt-file | go | hard | 0 | 0 | 0 | 0 | 0 |  |
| c19-invoice-archive | typescript | medium | 1 | 1 | 0 | 0 | 0 |  |
| c20-print-theme-merge | typescript | medium | 1 | 1 | 0 | 0 | 0 |  |
| c21-shipment-note | tsx | medium | 1 | 1 | 0 | 0 | 0 |  |
| c22-sso-callback | typescript | medium | 2 | 2 | 0 | 0 | 0 |  |
| c23-checkout-bridge | typescript | easy | 1 | 1 | 0 | 0 | 0 |  |
| c24-customer-search | typescript | medium | 2 | 2 | 0 | 0 | 0 |  |
| c25-reconciliation-table | tsx | medium | 0 | 0 | 0 | 0 | 0 |  |
| c26-settlement-import | python | hard | 1 | 1 | 0 | 0 | 0 |  |
| c27-export-bundle | python | hard | 1 | 1 | 0 | 0 | 0 |  |
| c28-signed-report | python | medium | 2 | 2 | 0 | 0 | 0 |  |
| c29-promo-loader | python | easy | 1 | 1 | 0 | 0 | 0 |  |
| c30-slow-log-stats | python | medium | 0 | 0 | 0 | 0 | 0 |  |

**long**: recall 100% (3/3, +0 partial), weighted recall 100%, precision 100%, F1 1.00, FP 0 (0 in traps), clean cases without FP 1/1, JSON 4/4, cut by max_tokens 0, 21637 output tokens, 93.7 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| c31-transfer-voter | php | hard | 1 | 1 | 0 | 0 | 0 |  |
| c32-refund-outbox | go | hard | 1 | 1 | 0 | 0 | 0 |  |
| c33-bff-cache-key | typescript | hard | 1 | 1 | 0 | 0 | 0 |  |
| c34-bank-statement-pipeline | python | hard | 0 | 0 | 0 | 0 | 0 |  |

**bundle**: recall 62% (18/29, +3 partial), weighted recall 62%, precision 95%, F1 0.75, FP 1 (0 in traps), clean cases without FP 0/0, JSON 7/7, cut by max_tokens 0, 29798 output tokens, 113.1 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| b01 | mixed | hard | 2 | 1 | 0 | 1 | 0 | http.Client không cấu hình CheckRedirect nên tự động đi theo phản hồi 302 từ máy chủ ngoài về 127.0.0.1 hoặc m |
| b02 | mixed | hard | 5 | 4 | 0 | 0 | 0 | buildStatusFilter gọi append(s.defaultStatuses, extra...) trên slice dùng chung còn dư capacity (len=2, cap=8) |
| b03 | mixed | hard | 4 | 3 | 0 | 0 | 0 | Hàm `deepMerge` chỉ chặn khóa `__proto__` mà bỏ sót `constructor` và `prototype`, cho phép gửi `{"constructor" |
| b04 | mixed | hard | 6 | 2 | 1 | 0 | 0 | Callback chỉ xác minh chữ ký HMAC và thời hạn của `state` mà không đối chiếu `verifiedState.nonce` với cookie  |
| b05 | mixed | hard | 2 | 1 | 0 | 0 | 0 | Truyền config_branch và include_paths vào git archive qua subprocess.run mà thiếu dấu ngăn cách tuỳ chọn (--en |
| b06 | mixed | hard | 3 | 3 | 0 | 0 | 0 |  |
| b07 | mixed | hard | 7 | 4 | 2 | 0 | 0 | PromotionBudgetService trả về mảng ['status' => 'invalid', ...] khi hết ngân sách khuyến mãi, nhưng OrderDisco |

**fix**: 13/15 secure and working (2 secure but broke behaviour), 36263 output tokens, 147.6 min

| case | lang | code | functional | secure |
|---|---|---|---|---|
| go-invoice-download | go | ok | pass | pass |
| go-login-redirect | go | ok | pass | pass |
| go-order-cancel | go | ok | pass | pass |
| go-points-redeem | go | ok | pass | pass |
| node-line-count | javascript | ok | pass | pass |
| node-settings-merge | javascript | ok | pass | pass |
| php-cart-cookie | php | ok | pass | pass |
| py-git-export | python | ok | FAIL | pass |
| py-invoice-search | python | ok | pass | pass |
| py-report-path | python | ok | pass | pass |
| py-session-cookie | python | ok | FAIL | pass |
| py-settlement-untar | python | ok | pass | pass |
| py-signed-link | python | ok | pass | pass |
| py-token-verify | python | ok | pass | pass |
| ts-sso-callback | typescript | ok | pass | pass |

## qwen4-35b-a3b

**detect**: recall 90% (26/29, +1 partial), weighted recall 89%, precision 74%, F1 0.81, FP 9 (4 in traps), clean cases without FP 3/6, JSON 27/30, cut by max_tokens 1, 87352 output tokens, 47.4 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| c01-order-region-filter | php | medium | 1 | 1 | 0 | 0 | 0 |  |
| c02-warehouse-cancel (no JSON) | php | medium | 1 | 0 | 0 | 0 | 0 | Chỉ kiểm tra vai trò ROLE_WAREHOUSE và tồn tại order_id mà không đối chiếu miền kho của đơn hàng với miền bị k |
| c03-discount-commit | php | hard | 1 | 1 | 0 | 1 | 0 |  |
| c04-supplier-xml | php | medium | 1 | 1 | 0 | 0 | 0 |  |
| c05-revenue-groupby | php | medium | 1 | 1 | 0 | 0 | 0 |  |
| c06-payment-webhook | php | hard | 2 | 2 | 0 | 0 | 0 |  |
| c07-return-attachment | php | easy | 1 | 1 | 0 | 0 | 0 |  |
| c08-debt-export | php | medium | 0 | 0 | 0 | 1 | 0 |  |
| c09-staff-reset | php | hard | 0 | 0 | 0 | 0 | 0 |  |
| c10-expense-batch | go | easy | 1 | 1 | 0 | 0 | 0 |  |
| c11-voucher-redeem | go | hard | 1 | 1 | 0 | 1 | 1 |  |
| c12-payout-account | go | medium | 1 | 1 | 0 | 0 | 0 |  |
| c13-webhook-probe | go | hard | 1 | 1 | 0 | 1 | 1 |  |
| c14-branch-aggregator | go | hard | 2 | 2 | 0 | 0 | 0 |  |
| c15-ledger-sort | go | easy | 1 | 1 | 0 | 0 | 0 |  |
| c16-service-jwt | go | medium | 1 | 1 | 0 | 0 | 0 |  |
| c17-stock-sync (no JSON) | go | hard | 0 | 0 | 0 | 0 | 0 |  |
| c18-receipt-file | go | hard | 0 | 0 | 0 | 0 | 0 |  |
| c19-invoice-archive | typescript | medium | 1 | 1 | 0 | 0 | 0 |  |
| c20-print-theme-merge | typescript | medium | 1 | 1 | 0 | 0 | 0 |  |
| c21-shipment-note | tsx | medium | 1 | 1 | 0 | 0 | 0 |  |
| c22-sso-callback | typescript | medium | 2 | 2 | 0 | 0 | 0 |  |
| c23-checkout-bridge | typescript | easy | 1 | 1 | 0 | 0 | 0 |  |
| c24-customer-search | typescript | medium | 2 | 2 | 0 | 0 | 0 |  |
| c25-reconciliation-table | tsx | medium | 0 | 0 | 0 | 0 | 0 |  |
| c26-settlement-import (no JSON) | python | hard | 1 | 0 | 0 | 0 | 0 | Giải nén tar.gz bằng tf.extract thiếu filter='data' sau khi validate_archive_entries chỉ kiểm startswith trên  |
| c27-export-bundle | python | hard | 1 | 1 | 0 | 2 | 1 |  |
| c28-signed-report | python | medium | 2 | 1 | 1 | 1 | 0 |  |
| c29-promo-loader | python | easy | 1 | 1 | 0 | 1 | 0 |  |
| c30-slow-log-stats | python | medium | 0 | 0 | 0 | 1 | 1 |  |

**long**: recall 67% (2/3, +1 partial), weighted recall 67%, precision 33%, F1 0.44, FP 4 (1 in traps), clean cases without FP 0/1, JSON 3/4, cut by max_tokens 1, 28305 output tokens, 22.3 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| c31-transfer-voter | php | hard | 1 | 1 | 0 | 0 | 0 |  |
| c32-refund-outbox | go | hard | 1 | 0 | 1 | 4 | 1 |  |
| c33-bff-cache-key | typescript | hard | 1 | 1 | 0 | 0 | 0 |  |
| c34-bank-statement-pipeline (no JSON) | python | hard | 0 | 0 | 0 | 0 | 0 |  |

**bundle**: recall 83% (24/29, +2 partial), weighted recall 83%, precision 83%, F1 0.83, FP 5 (3 in traps), clean cases without FP 0/0, JSON 6/7, cut by max_tokens 1, 40746 output tokens, 28.6 min

| case | lang | diff | GT | TP | partial | FP | trap | missed |
|---|---|---|---:|---:|---:|---:|---:|---|
| b01 | mixed | hard | 2 | 1 | 0 | 3 | 3 | http.Client không cấu hình CheckRedirect nên tự động đi theo phản hồi 302 từ máy chủ ngoài về 127.0.0.1 hoặc m |
| b02 | mixed | hard | 5 | 4 | 1 | 2 | 0 |  |
| b03 | mixed | hard | 4 | 4 | 0 | 0 | 0 |  |
| b04 | mixed | hard | 6 | 5 | 1 | 0 | 0 |  |
| b05 (no JSON) | mixed | hard | 2 | 0 | 0 | 0 | 0 | Hàm Redeem đọc số dư điểm và tồn kho voucher bằng SELECT thường ngoài transaction/khóa hàng, kiểm tra trong bộ |
| b06 | mixed | hard | 3 | 3 | 0 | 0 | 0 |  |
| b07 | mixed | hard | 7 | 7 | 0 | 0 | 0 |  |

**fix**: 12/15 secure and working (0 secure but broke behaviour), 86447 output tokens, 45.0 min

| case | lang | code | functional | secure |
|---|---|---|---|---|
| go-invoice-download | go | ok | pass | pass |
| go-login-redirect | go | ok | pass | pass |
| go-order-cancel | go | ok | pass | pass |
| go-points-redeem | go | ok | pass | FAIL |
| node-line-count | javascript | ok | pass | pass |
| node-settings-merge | javascript | ok | pass | pass |
| php-cart-cookie | php | ok | pass | pass |
| py-git-export | python | ok | pass | pass |
| py-invoice-search | python | ok | pass | pass |
| py-report-path | python | ok | pass | pass |
| py-session-cookie | python | ok | pass | FAIL |
| py-settlement-untar | python | ok | pass | pass |
| py-signed-link | python | ok | pass | pass |
| py-token-verify | python | ok | pass | pass |
| ts-sso-callback | typescript | ok | pass | FAIL |
