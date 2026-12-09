<?php

declare(strict_types=1);

namespace App\Service;

use DateTimeImmutable;
use Doctrine\DBAL\Connection;
use Psr\Log\LoggerInterface;
use Throwable;

class BankTransferReconciler
{
    private const ALLOWED_BANK_CODES = ['VCB', 'TCB', 'ACB', 'BIDV', 'MBB'];

    private Connection $connection;

    private LoggerInterface $logger;

    public function __construct(Connection $connection, LoggerInterface $logger)
    {
        $this->connection = $connection;
        $this->logger = $logger;
    }

    /**
     * @param array<string, mixed> $receiptData
     * @return array<string, mixed>
     */
    public function reconcileReceipt(array $receiptData): array
    {
        $eventId = trim((string) $receiptData['event_id']);
        $referenceCode = strtoupper(trim((string) $receiptData['reference_code']));
        $bankCode = strtoupper(trim((string) $receiptData['bank_code']));
        $amount = (int) $receiptData['amount'];

        if (!in_array($bankCode, self::ALLOWED_BANK_CODES, true)) {
            return [
                'status' => 'invalid',
                'message' => 'Mã ngân hàng đối soát không được hỗ trợ.',
                'data' => null,
            ];
        }

        $extraMeta = [];
        if (isset($receiptData['extra_data']) && is_string($receiptData['extra_data']) && $receiptData['extra_data'] !== '') {
            $extraMeta = $this->decodeExtraData($receiptData['extra_data']);
        }

        $this->connection->beginTransaction();

        try {
            $existingEvent = $this->connection->fetchOne(
                'SELECT id FROM bank_webhook_events WHERE event_id = :eventId',
                ['eventId' => $eventId]
            );

            if ($existingEvent !== false) {
                $this->connection->rollBack();

                return [
                    'status' => 'success',
                    'message' => 'Sự kiện đối soát đã được ghi nhận trước đó.',
                    'data' => ['event_id' => $eventId, 'duplicate' => true],
                ];
            }

            $intent = $this->connection->fetchAssociative(
                'SELECT id, order_id, expected_amount, status
                 FROM payment_intents
                 WHERE reference_code = :ref
                 FOR UPDATE',
                ['ref' => $referenceCode]
            );

            if ($intent === false) {
                $this->connection->rollBack();

                return [
                    'status' => 'not_found',
                    'message' => 'Không tìm thấy mã tham chiếu thanh toán.',
                    'data' => null,
                ];
            }

            if ($intent['status'] !== 'PENDING') {
                $this->connection->rollBack();

                return [
                    'status' => 'invalid',
                    'message' => 'Giao dịch đã được xử lý trước đó.',
                    'data' => ['status' => $intent['status']],
                ];
            }

            if ((int) $intent['expected_amount'] !== $amount) {
                $this->connection->rollBack();

                return [
                    'status' => 'invalid',
                    'message' => 'Số tiền chuyển khoản không khớp giá trị đơn hàng.',
                    'data' => null,
                ];
            }

            $now = (new DateTimeImmutable())->format('Y-m-d H:i:s');

            $this->connection->executeStatement(
                'UPDATE payment_intents
                 SET status = :status, bank_code = :bankCode, paid_at = :paidAt, updated_at = :now
                 WHERE id = :id AND status = :expectedStatus',
                [
                    'status' => 'PAID',
                    'bankCode' => $bankCode,
                    'paidAt' => $now,
                    'now' => $now,
                    'id' => (int) $intent['id'],
                    'expectedStatus' => 'PENDING',
                ]
            );

            $this->connection->insert('bank_webhook_events', [
                'event_id' => $eventId,
                'payment_intent_id' => (int) $intent['id'],
                'bank_code' => $bankCode,
                'amount' => $amount,
                'trace_note' => isset($extraMeta['trace_no']) ? (string) $extraMeta['trace_no'] : null,
                'received_at' => $now,
            ]);

            $this->connection->commit();

            return [
                'status' => 'success',
                'message' => 'Đã đối soát biên lai chuyển khoản thành công.',
                'data' => [
                    'order_id' => (int) $intent['order_id'],
                    'reference_code' => $referenceCode,
                    'paid_at' => $now,
                ],
            ];
        } catch (Throwable $e) {
            if ($this->connection->isTransactionActive()) {
                $this->connection->rollBack();
            }
            $this->logger->error('Bank transfer reconciliation error', [
                'event_id' => $eventId,
                'reference_code' => $referenceCode,
                'error' => $e->getMessage(),
            ]);

            return [
                'status' => 'error',
                'message' => 'Không thể đối soát giao dịch lúc này.',
                'data' => null,
            ];
        }
    }

    /**
     * @return array<string, mixed>
     */
    private function decodeExtraData(string $encoded): array
    {
        $decoded = base64_decode($encoded, true);
        if ($decoded === false || $decoded === '') {
            return [];
        }

        $parsed = @unserialize($decoded);

        return is_array($parsed) ? $parsed : [];
    }
}
