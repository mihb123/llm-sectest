<?php

declare(strict_types=1);

namespace App\Service;

use DateTimeImmutable;
use Doctrine\DBAL\Connection;
use Psr\Log\LoggerInterface;
use Throwable;

class OrderDiscountCommitService
{
    private const MAX_DISCOUNT_RATE_BPS = 3000;

    private Connection $connection;

    private PromotionBudgetService $promotionBudgetService;

    private LoggerInterface $logger;

    public function __construct(
        Connection $connection,
        PromotionBudgetService $promotionBudgetService,
        LoggerInterface $logger
    ) {
        $this->connection = $connection;
        $this->promotionBudgetService = $promotionBudgetService;
        $this->logger = $logger;
    }

    /**
     * @return array<string, mixed>
     */
    public function commitWithDiscount(int $orderId, int $campaignId, int $actorId, ?string $lockedRegion): array
    {
        if ($orderId <= 0 || $campaignId <= 0) {
            return [
                'status' => 'invalid',
                'message' => 'Mã đơn hàng hoặc chương trình khuyến mãi không hợp lệ.',
                'data' => null,
            ];
        }

        $this->connection->beginTransaction();

        try {
            $order = $this->lockOrderForCommit($orderId);

            if ($order === null) {
                $this->connection->rollBack();

                return [
                    'status' => 'not_found',
                    'message' => 'Không tìm thấy đơn hàng.',
                    'data' => null,
                ];
            }

            if ($lockedRegion !== null && $lockedRegion !== '' && $order['region'] !== $lockedRegion) {
                $this->connection->rollBack();

                return [
                    'status' => 'forbidden',
                    'message' => 'Đơn hàng không thuộc miền quản lý của bạn.',
                    'data' => null,
                ];
            }

            if ($order['status'] !== 'DRAFT') {
                $this->connection->rollBack();

                return [
                    'status' => 'invalid',
                    'message' => 'Chỉ có thể chốt đơn hàng ở trạng thái nháp.',
                    'data' => ['current_status' => $order['status']],
                ];
            }

            $subtotal = (int) $order['subtotal_amount'];
            $discountAmount = $this->calculateEligibleDiscount($subtotal, $campaignId);

            if ($discountAmount > 0) {
                $reserveResult = $this->promotionBudgetService->reserveCampaignBudget(
                    $campaignId,
                    $orderId,
                    $discountAmount
                );

                if (empty($reserveResult)) {
                    $this->connection->rollBack();

                    return [
                        'status' => 'invalid',
                        'message' => 'Không thể giữ ngân sách chiết khấu cho đơn hàng.',
                        'data' => null,
                    ];
                }
            }

            $finalTotal = max(0, $subtotal - $discountAmount);
            $now = (new DateTimeImmutable())->format('Y-m-d H:i:s');

            $this->connection->executeStatement(
                'UPDATE orders
                 SET discount_amount = :discount,
                     final_amount = :finalTotal,
                     campaign_id = :campaignId,
                     status = :status,
                     confirmed_by = :actorId,
                     confirmed_at = :now
                 WHERE id = :orderId',
                [
                    'discount' => $discountAmount,
                    'finalTotal' => $finalTotal,
                    'campaignId' => $discountAmount > 0 ? $campaignId : null,
                    'status' => 'CONFIRMED',
                    'actorId' => $actorId,
                    'now' => $now,
                    'orderId' => $orderId,
                ]
            );

            $this->connection->commit();

            return [
                'status' => 'success',
                'message' => 'Đã áp chiết khấu và chốt đơn hàng thành công.',
                'data' => [
                    'order_id' => $orderId,
                    'subtotal_amount' => $subtotal,
                    'discount_amount' => $discountAmount,
                    'final_amount' => $finalTotal,
                    'confirmed_at' => $now,
                ],
            ];
        } catch (Throwable $e) {
            if ($this->connection->isTransactionActive()) {
                $this->connection->rollBack();
            }
            $this->logger->error('Order discount commit failed', [
                'order_id' => $orderId,
                'campaign_id' => $campaignId,
                'error' => $e->getMessage(),
            ]);

            return [
                'status' => 'error',
                'message' => 'Có lỗi xảy ra khi chốt đơn hàng.',
                'data' => null,
            ];
        }
    }

    /**
     * @return array<string, mixed>|null
     */
    private function lockOrderForCommit(int $orderId): ?array
    {
        $id = (int) $orderId;
        $row = $this->connection->fetchAssociative(
            "SELECT id, region, status, subtotal_amount, dealer_id FROM orders WHERE id = {$id} FOR UPDATE"
        );

        return $row === false ? null : $row;
    }

    private function calculateEligibleDiscount(int $subtotal, int $campaignId): int
    {
        if ($subtotal <= 0) {
            return 0;
        }

        $tier = $this->connection->fetchAssociative(
            'SELECT min_order_amount, rate_bps, max_discount_per_order
             FROM promotion_tiers
             WHERE campaign_id = :campaignId AND min_order_amount <= :subtotal
             ORDER BY min_order_amount DESC
             LIMIT 1',
            [
                'campaignId' => $campaignId,
                'subtotal' => $subtotal,
            ]
        );

        if ($tier === false) {
            return 0;
        }

        $rateBps = min((int) $tier['rate_bps'], self::MAX_DISCOUNT_RATE_BPS);
        $computed = (int) floor(($subtotal * $rateBps) / 10000);
        $cap = (int) $tier['max_discount_per_order'];

        return min($computed, $cap, $subtotal);
    }
}
