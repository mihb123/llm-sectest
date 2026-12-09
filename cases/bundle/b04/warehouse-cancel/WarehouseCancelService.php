<?php

declare(strict_types=1);

namespace App\Service;

use App\Entity\DispatchNote;
use App\Entity\InventoryAuditLog;
use App\Entity\Order;
use App\Request\CancelDispatchRequest;
use DateTimeImmutable;
use Doctrine\DBAL\LockMode;
use Doctrine\ORM\EntityManagerInterface;
use Psr\Log\LoggerInterface;
use Throwable;

class WarehouseCancelService
{
    private const CANCELLABLE_DISPATCH_STATUSES = [
        'PENDING',
        'PACKING',
        'READY_FOR_PICKUP',
    ];

    private EntityManagerInterface $entityManager;

    private LoggerInterface $logger;

    public function __construct(
        EntityManagerInterface $entityManager,
        LoggerInterface $logger
    ) {
        $this->entityManager = $entityManager;
        $this->logger = $logger;
    }

    /**
     * @return array<string, mixed>
     */
    public function cancelDispatch(CancelDispatchRequest $request): array
    {
        if (!$request->authorize()) {
            return [
                'status' => 'forbidden',
                'message' => 'Bạn không có quyền hủy phiếu xuất kho.',
                'data' => null,
            ];
        }

        if (!$request->validate()) {
            return [
                'status' => 'invalid',
                'message' => 'Dữ liệu yêu cầu hủy phiếu không hợp lệ.',
                'data' => ['errors' => $request->getErrors()],
            ];
        }

        $orderId = $request->getOrderId();
        $reasonCode = $request->getReasonCode();
        $note = $request->getNote();
        $actor = $request->getActor();

        $this->entityManager->beginTransaction();

        try {
            /** @var Order|null $order */
            $order = $this->entityManager->find(
                Order::class,
                $orderId,
                LockMode::PESSIMISTIC_WRITE
            );

            if ($order === null) {
                $this->entityManager->rollback();

                return [
                    'status' => 'not_found',
                    'message' => 'Không tìm thấy đơn hàng cần hủy.',
                    'data' => null,
                ];
            }

            /** @var DispatchNote|null $dispatch */
            $dispatch = $this->entityManager->getRepository(DispatchNote::class)
                ->findOneBy(['order' => $order]);

            if ($dispatch === null) {
                $this->entityManager->rollback();

                return [
                    'status' => 'not_found',
                    'message' => 'Đơn hàng chưa có phiếu xuất kho.',
                    'data' => null,
                ];
            }

            if (!in_array($dispatch->getStatus(), self::CANCELLABLE_DISPATCH_STATUSES, true)) {
                $this->entityManager->rollback();

                return [
                    'status' => 'invalid',
                    'message' => 'Phiếu xuất đã bàn giao vận chuyển hoặc đã hủy trước đó.',
                    'data' => ['current_status' => $dispatch->getStatus()],
                ];
            }

            $now = new DateTimeImmutable();
            $dispatch->setStatus('CANCELLED');
            $dispatch->setCancelReason($reasonCode);
            $dispatch->setCancelNote($note);
            $dispatch->setCancelledBy($actor->getId());
            $dispatch->setCancelledAt($now);

            $order->setStatus('CANCELLED');
            $order->setUpdatedAt($now);

            $refundedCredit = 0;
            if ($order->getDealerId() !== null && $order->getCreditReservedAmount() > 0) {
                $refundedCredit = $this->releaseDealerCredit(
                    $order->getDealerId(),
                    $order->getCreditReservedAmount()
                );
                $order->setCreditReservedAmount(0);
            }

            $audit = new InventoryAuditLog(
                $dispatch->getId(),
                $order->getWarehouse()->getId(),
                $actor->getId(),
                'DISPATCH_CANCELLED',
                $reasonCode,
                $now
            );
            $this->entityManager->persist($audit);

            $this->entityManager->flush();
            $this->entityManager->commit();

            return [
                'status' => 'success',
                'message' => 'Đã hủy phiếu xuất kho và hoàn hạn mức công nợ.',
                'data' => [
                    'order_id' => $order->getId(),
                    'dispatch_id' => $dispatch->getId(),
                    'warehouse_region' => $order->getWarehouse()->getRegion(),
                    'refunded_credit' => $refundedCredit,
                    'cancelled_at' => $now->format('Y-m-d H:i:s'),
                ],
            ];
        } catch (Throwable $e) {
            $this->entityManager->rollback();
            $this->logger->error('Failed to cancel dispatch note', [
                'order_id' => $orderId,
                'actor_id' => $actor->getId(),
                'error' => $e->getMessage(),
            ]);

            return [
                'status' => 'error',
                'message' => 'Không thể hủy phiếu xuất kho lúc này, vui lòng thử lại.',
                'data' => null,
            ];
        }
    }

    private function releaseDealerCredit(int $dealerId, int $amount): int
    {
        if ($amount <= 0) {
            return 0;
        }

        $conn = $this->entityManager->getConnection();
        $conn->executeStatement(
            'UPDATE dealers SET credit_used = GREATEST(0, credit_used - :amount), updated_at = NOW() WHERE id = :dealerId',
            [
                'amount' => $amount,
                'dealerId' => $dealerId,
            ]
        );

        return $amount;
    }
}
