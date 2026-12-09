<?php

declare(strict_types=1);

namespace App\Service;

use DateTimeImmutable;
use Doctrine\DBAL\Connection;
use Psr\Log\LoggerInterface;
use Throwable;

class PromotionBudgetService
{
    private Connection $connection;

    private LoggerInterface $logger;

    public function __construct(Connection $connection, LoggerInterface $logger)
    {
        $this->connection = $connection;
        $this->logger = $logger;
    }

    /**
     * @return array<string, mixed>
     */
    public function reserveCampaignBudget(int $campaignId, int $orderId, int $discountAmount): array
    {
        if ($campaignId <= 0 || $orderId <= 0 || $discountAmount <= 0) {
            return [
                'status' => 'invalid',
                'message' => 'Thông số giữ ngân sách khuyến mãi không hợp lệ.',
                'data' => null,
            ];
        }

        try {
            $now = (new DateTimeImmutable())->format('Y-m-d H:i:s');

            $campaign = $this->connection->fetchAssociative(
                'SELECT id, code, status, max_budget, used_budget, starts_at, ends_at
                 FROM promotion_campaigns
                 WHERE id = :id',
                ['id' => $campaignId]
            );

            if ($campaign === false) {
                return [
                    'status' => 'not_found',
                    'message' => 'Chương trình khuyến mãi không tồn tại.',
                    'data' => null,
                ];
            }

            if ($campaign['status'] !== 'ACTIVE' || $campaign['starts_at'] > $now || $campaign['ends_at'] < $now) {
                return [
                    'status' => 'invalid',
                    'message' => 'Chương trình khuyến mãi chưa bắt đầu hoặc đã kết thúc.',
                    'data' => ['campaign_code' => $campaign['code']],
                ];
            }

            $affected = $this->connection->executeStatement(
                'UPDATE promotion_campaigns
                 SET used_budget = used_budget + :amount, updated_at = :now
                 WHERE id = :id
                   AND status = :status
                   AND used_budget + :amount <= max_budget',
                [
                    'amount' => $discountAmount,
                    'now' => $now,
                    'id' => $campaignId,
                    'status' => 'ACTIVE',
                ]
            );

            if ($affected !== 1) {
                return [
                    'status' => 'invalid',
                    'message' => 'Ngân sách chương trình khuyến mãi đã hết hạn mức.',
                    'data' => [
                        'campaign_id' => $campaignId,
                        'remaining_budget' => max(0, (int) $campaign['max_budget'] - (int) $campaign['used_budget']),
                    ],
                ];
            }

            $this->connection->insert('promotion_budget_ledger', [
                'campaign_id' => $campaignId,
                'order_id' => $orderId,
                'reserved_amount' => $discountAmount,
                'created_at' => $now,
            ]);

            $reservationId = (int) $this->connection->lastInsertId();

            return [
                'status' => 'success',
                'message' => 'Đã giữ ngân sách khuyến mãi.',
                'data' => [
                    'reservation_id' => $reservationId,
                    'campaign_code' => $campaign['code'],
                    'reserved_amount' => $discountAmount,
                ],
            ];
        } catch (Throwable $e) {
            $this->logger->error('Unable to reserve promotion budget', [
                'campaign_id' => $campaignId,
                'order_id' => $orderId,
                'error' => $e->getMessage(),
            ]);

            return [
                'status' => 'error',
                'message' => 'Lỗi hệ thống khi kiểm tra hạn mức khuyến mãi.',
                'data' => null,
            ];
        }
    }
}
