<?php

declare(strict_types=1);

namespace App\Service;

use App\Entity\StockTransfer;
use App\Repository\StockTransferRepository;
use App\Repository\WarehouseInventoryRepository;
use App\Security\StaffUser;
use App\Security\Voter\WarehouseVoter;
use DateTimeImmutable;
use Doctrine\DBAL\Connection;
use DomainException;
use InvalidArgumentException;
use Psr\Log\LoggerInterface;
use Symfony\Component\HttpKernel\Exception\NotFoundHttpException;
use Symfony\Component\Security\Core\Authorization\AuthorizationCheckerInterface;
use Symfony\Component\Security\Core\Exception\AccessDeniedException;
use Throwable;

class TransferService
{
    private Connection $connection;
    private StockTransferRepository $transfers;
    private WarehouseInventoryRepository $inventory;
    private AuthorizationCheckerInterface $authChecker;
    private LoggerInterface $logger;

    public function __construct(
        Connection $connection,
        StockTransferRepository $transfers,
        WarehouseInventoryRepository $inventory,
        AuthorizationCheckerInterface $authChecker,
        LoggerInterface $logger
    ) {
        $this->connection = $connection;
        $this->transfers = $transfers;
        $this->inventory = $inventory;
        $this->authChecker = $authChecker;
        $this->logger = $logger;
    }

    /**
     * @param array<string, mixed> $filters
     * @return array<string, mixed>
     */
    public function listTransfers(StaffUser $actor, array $filters): array
    {
        $scope = $this->resolveScope($actor);
        if (!$scope['unrestricted'] && $scope['warehouse_ids'] === []) {
            return ['items' => [], 'pagination' => ['page' => (int) $filters['page'], 'limit' => (int) $filters['limit'], 'total' => 0, 'total_pages' => 0]];
        }
        return $this->transfers->searchTransfers($filters, $scope['warehouse_ids'], $scope['unrestricted']);
    }

    /** @return array<string, mixed> */
    public function getTransferDetail(int $transferId): array
    {
        $transfer = $this->transfers->findById($transferId);
        if ($transfer === null) {
            throw new NotFoundHttpException(sprintf('Transfer #%d not found.', $transferId));
        }
        if (!$this->authChecker->isGranted(WarehouseVoter::TRANSFER_VIEW, $transfer)) {
            throw new AccessDeniedException('Not authorized to view this transfer.');
        }
        return $transfer->toArray();
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function createTransfer(StaffUser $actor, array $payload): array
    {
        $src = $this->inventory->findActiveWarehouse((int) $payload['source_warehouse_id']);
        $dst = $this->inventory->findActiveWarehouse((int) $payload['destination_warehouse_id']);
        if ($src === null || $dst === null) {
            throw new NotFoundHttpException('Source or destination warehouse is inactive.');
        }
        if (!$this->authChecker->isGranted(WarehouseVoter::TRANSFER_CREATE, $src)) {
            throw new AccessDeniedException('Not authorized to create transfers from this warehouse.');
        }

        $now = new DateTimeImmutable();
        $skuIds = array_column($payload['items'], 'sku_id');

        $transferId = $this->tx(function () use ($actor, $payload, $src, $dst, $skuIds, $now): int {
            $stock = $this->inventory->lockStockRowsForUpdate((int) $src['id'], $skuIds);
            $items = [];
            foreach ($payload['items'] as $row) {
                $skuId = (int) $row['sku_id'];
                $qty = (int) $row['requested_qty'];
                if (!isset($stock[$skuId]) || (int) $stock[$skuId]['available_qty'] < $qty) {
                    throw new DomainException(sprintf('Insufficient stock for SKU #%d.', $skuId));
                }
                $items[] = [
                    'sku_id' => $skuId,
                    'sku_code' => (string) $stock[$skuId]['sku_code'],
                    'requested_qty' => $qty,
                    'dispatched_qty' => 0,
                    'received_qty' => 0,
                    'damaged_qty' => 0,
                    'unit_cost_cents' => (int) $stock[$skuId]['unit_cost_cents'],
                ];
            }

            $code = sprintf('TRF-%s%s-%s-%s', $src['region'][0], $dst['region'][0], $now->format('Ymd'), strtoupper(bin2hex(random_bytes(3))));
            $newId = $this->transfers->insertTransfer([
                'transfer_code' => $code,
                'source_warehouse_id' => (int) $src['id'],
                'source_region' => (string) $src['region'],
                'destination_warehouse_id' => (int) $dst['id'],
                'destination_region' => (string) $dst['region'],
                'status' => StockTransfer::STATUS_DRAFT,
                'created_by_user_id' => $actor->getId(),
                'notes' => $payload['notes'],
                'created_at' => $now->format('Y-m-d H:i:s'),
                'updated_at' => $now->format('Y-m-d H:i:s'),
            ]);

            $this->transfers->replaceTransferItems($newId, $items);
            foreach ($items as $item) {
                $qty = (int) $item['requested_qty'];
                $this->moveStock((int) $src['id'], (int) $item['sku_id'], $newId, 'available', -$qty, 'TRANSFER_RESERVE', $actor, $now);
                $this->inventory->applyColumnDelta((int) $src['id'], (int) $item['sku_id'], 'reserved', $qty, $now);
            }

            return $newId;
        });

        return $this->reloadOrFail($transferId);
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function updateDraft(StaffUser $actor, int $transferId, array $payload): array
    {
        $now = new DateTimeImmutable();

        $this->tx(function () use ($actor, $transferId, $payload, $now): void {
            $transfer = $this->lockAndAuthorize($transferId, 'TRANSFER_EDIT', 'Not authorized to edit this transfer.');
            if (!$transfer->canEditDraft()) {
                throw new DomainException(sprintf('Transfer %s cannot be edited in status %s.', $transfer->getTransferCode(), $transfer->getStatus()));
            }

            $this->transfers->updateDraftHeader($transferId, [
                'notes' => $payload['has_notes'] ? $payload['notes'] : $transfer->getNotes(),
                'updated_at' => $now->format('Y-m-d H:i:s'),
            ]);
            $this->logger->info('Transfer draft updated.', ['transfer_id' => $transferId, 'actor_id' => $actor->getId()]);
        });

        return $this->reloadOrFail($transferId);
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function dispatchTransfer(StaffUser $actor, int $transferId, array $payload): array
    {
        $now = new DateTimeImmutable();

        $this->tx(function () use ($actor, $transferId, $payload, $now): void {
            $transfer = $this->lockAndAuthorize($transferId, 'TRANSFER_DISPATCH', 'Not authorized to dispatch this transfer.');
            if (!$transfer->canDispatch()) {
                throw new DomainException(sprintf('Transfer %s cannot be dispatched from status %s.', $transfer->getTransferCode(), $transfer->getStatus()));
            }

            $existing = $transfer->getItemsIndexedBySkuId();
            $overrides = $payload['dispatched_items'];
            foreach (array_keys($overrides) as $skuId) {
                if (!isset($existing[$skuId])) {
                    throw new InvalidArgumentException(sprintf('SKU #%d does not belong to transfer.', $skuId));
                }
            }

            $srcWid = $transfer->getSourceWarehouseId();
            $stock = $this->inventory->lockStockRowsForUpdate($srcWid, array_keys($existing));
            $updates = [];
            $total = 0;

            foreach ($existing as $skuId => $item) {
                $req = (int) $item['requested_qty'];
                $disp = $overrides[$skuId] ?? $req;
                if ($disp > $req || !isset($stock[$skuId]) || (int) $stock[$skuId]['reserved_qty'] < $req) {
                    throw new DomainException(sprintf('Invalid dispatch quantity for SKU #%d.', $skuId));
                }

                $this->inventory->applyColumnDelta($srcWid, $skuId, 'reserved', -$req, $now);
                if ($req > $disp) {
                    $this->inventory->applyColumnDelta($srcWid, $skuId, 'available', $req - $disp, $now);
                }
                $this->inventory->applyColumnDelta($srcWid, $skuId, 'in_transit', $disp, $now);
                $this->inventory->recordStockMovementLedger($srcWid, $skuId, $transferId, 'TRANSFER_DISPATCH', -$disp, $actor->getId(), $now);
                $updates[$skuId] = $disp;
                $total += $disp;
            }

            if ($total <= 0) {
                throw new DomainException('Total dispatched quantity must be positive.');
            }

            $this->transfers->updateDispatchedItemQuantities($transferId, $updates);
            $this->transfers->markDispatched($transferId, (string) $payload['carrier_code'], (string) $payload['tracking_number'], $actor->getId(), $now);
            $this->logger->info('Transfer dispatched.', ['transfer_id' => $transferId, 'actor_id' => $actor->getId(), 'qty' => $total]);
        });

        return $this->reloadOrFail($transferId);
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function recordArrivalInspection(StaffUser $actor, int $transferId, array $payload): array
    {
        $now = new DateTimeImmutable();

        $this->tx(function () use ($actor, $transferId, $payload, $now): void {
            $transfer = $this->lockAndAuthorize($transferId, 'TRANSFER_RECEIVE', 'Only destination warehouse staff may log arrival inspections.');
            if (!$transfer->canReceive()) {
                throw new DomainException(sprintf('Inspection requires IN_TRANSIT status; got %s.', $transfer->getStatus()));
            }

            $this->transfers->recordInspectionResult($transferId, (string) $payload['dock_code'], (bool) $payload['seal_intact'], (string) $payload['condition_status'], $payload['inspection_note'], $now);
            $this->logger->info('Transfer arrival inspected.', ['transfer_id' => $transferId, 'actor_id' => $actor->getId()]);
        });

        return $this->reloadOrFail($transferId);
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function confirmReceive(StaffUser $actor, int $transferId, array $payload): array
    {
        $now = new DateTimeImmutable();

        $this->tx(function () use ($actor, $transferId, $payload, $now): void {
            $transfer = $this->lockAndAuthorize(
                $transferId,
                'TRANSFER_EDIT',
                'You are not authorized to confirm receipt for this transfer.'
            );

            if (!$transfer->canReceive()) {
                throw new DomainException(sprintf('Transfer %s cannot be received from status %s.', $transfer->getTransferCode(), $transfer->getStatus()));
            }

            $existing = $transfer->getItemsIndexedBySkuId();
            $submitted = $payload['items'];
            foreach (array_keys($submitted) as $skuId) {
                if (!isset($existing[$skuId])) {
                    throw new InvalidArgumentException(sprintf('SKU #%d is not part of transfer.', $skuId));
                }
            }
            foreach ($existing as $skuId => $item) {
                if (!isset($submitted[$skuId])) {
                    throw new InvalidArgumentException(sprintf('Missing receipt count for SKU #%d.', $skuId));
                }
                if ((int) $submitted[$skuId]['received_qty'] + (int) $submitted[$skuId]['damaged_qty'] > (int) $item['dispatched_qty']) {
                    throw new DomainException(sprintf('Received + damaged exceeds dispatched for SKU #%d.', $skuId));
                }
            }

            $srcWid = $transfer->getSourceWarehouseId();
            $dstWid = $transfer->getDestinationWarehouseId();
            $skuIds = array_keys($existing);
            $this->inventory->ensureInventoryRowsExist($dstWid, $existing, $now);

            $lockOrder = [$srcWid, $dstWid];
            sort($lockOrder, SORT_NUMERIC);
            $locked = [];
            foreach ($lockOrder as $wid) {
                $locked[$wid] = $this->inventory->lockStockRowsForUpdate($wid, $skuIds);
            }

            foreach ($existing as $skuId => $item) {
                $disp = (int) $item['dispatched_qty'];
                $rec = (int) $submitted[$skuId]['received_qty'];
                $dmg = (int) $submitted[$skuId]['damaged_qty'];
                $shortage = $disp - ($rec + $dmg);

                if (!isset($locked[$srcWid][$skuId]) || (int) $locked[$srcWid][$skuId]['in_transit_qty'] < $disp) {
                    throw new DomainException(sprintf('In-transit balance mismatch for SKU #%d.', $skuId));
                }

                $this->inventory->applyColumnDelta($srcWid, $skuId, 'in_transit', -$disp, $now);
                if ($rec > 0) {
                    $this->moveStock($dstWid, $skuId, $transferId, 'available', $rec, 'TRANSFER_RECEIVE', $actor, $now);
                }
                if ($dmg > 0) {
                    $this->moveStock($dstWid, $skuId, $transferId, 'quarantine', $dmg, 'TRANSFER_DAMAGED_QUARANTINE', $actor, $now);
                }
                if ($shortage > 0) {
                    $this->inventory->recordStockMovementLedger($dstWid, $skuId, $transferId, 'TRANSFER_IN_TRANSIT_SHORTAGE', -$shortage, $actor->getId(), $now);
                }
            }

            $this->transfers->updateReceivedItemQuantities($transferId, $submitted);
            $this->transfers->markReceived($transferId, (string) $payload['dock_code'], (bool) $payload['seal_intact'], $actor->getId(), $payload['receiver_note'], $now);
            $this->logger->info('Transfer receipt confirmed.', ['transfer_id' => $transferId, 'actor_id' => $actor->getId(), 'dst_wid' => $dstWid]);
        });

        return $this->reloadOrFail($transferId);
    }

    /**
     * @param array<string, mixed> $filters
     * @return array<string, mixed>
     */
    public function getThroughputReport(StaffUser $actor, array $filters): array
    {
        if (!$this->authChecker->isGranted(WarehouseVoter::WAREHOUSE_REPORT, ['region' => $filters['region'], 'warehouse_ids' => $filters['warehouse_ids']])) {
            throw new AccessDeniedException('Not authorized for requested report scope.');
        }

        $scope = $this->resolveScope($actor);
        if (!$scope['unrestricted']) {
            if ($scope['warehouse_ids'] === []) {
                throw new AccessDeniedException('No warehouses assigned.');
            }
            foreach ($filters['warehouse_ids'] as $wid) {
                if (!in_array((int) $wid, $scope['warehouse_ids'], true)) {
                    throw new AccessDeniedException('Warehouse outside your region scope.');
                }
            }
        }

        $effectiveWids = $filters['warehouse_ids'] !== [] ? $filters['warehouse_ids'] : $scope['warehouse_ids'];
        $unrestricted = $scope['unrestricted'] && $filters['warehouse_ids'] === [];

        return [
            'granularity' => (string) $filters['granularity'],
            'metric' => (string) $filters['metric'],
            'date_from' => $filters['date_from']->format('Y-m-d'),
            'date_to' => $filters['date_to']->format('Y-m-d'),
            'series' => $this->transfers->getInterRegionalThroughputReport($filters, $effectiveWids, $unrestricted),
        ];
    }

    private function lockAndAuthorize(int $transferId, string $attribute, string $deniedMessage): StockTransfer
    {
        $transfer = $this->transfers->findByIdForUpdate($transferId);
        if ($transfer === null) {
            throw new NotFoundHttpException(sprintf('Transfer #%d not found.', $transferId));
        }
        if (!$this->authChecker->isGranted($attribute, $transfer)) {
            throw new AccessDeniedException($deniedMessage);
        }
        return $transfer;
    }

    private function moveStock(int $wid, int $skuId, int $transferId, string $bucket, int $delta, string $type, StaffUser $actor, DateTimeImmutable $now): void
    {
        $this->inventory->applyColumnDelta($wid, $skuId, $bucket, $delta, $now);
        $this->inventory->recordStockMovementLedger($wid, $skuId, $transferId, $type, $delta, $actor->getId(), $now);
    }

    /**
     * @param callable(): mixed $callback
     * @return mixed
     */
    private function tx(callable $callback)
    {
        $this->connection->beginTransaction();
        try {
            $res = $callback();
            $this->connection->commit();
            return $res;
        } catch (Throwable $e) {
            $this->connection->rollBack();
            throw $e;
        }
    }

    /** @return array<string, mixed> */
    private function reloadOrFail(int $transferId): array
    {
        $reloaded = $this->transfers->findById($transferId);
        if ($reloaded === null) {
            throw new DomainException(sprintf('Transfer #%d could not be reloaded.', $transferId));
        }
        return $reloaded->toArray();
    }

    /** @return array{unrestricted: bool, warehouse_ids: int[]} */
    private function resolveScope(StaffUser $actor): array
    {
        if ($actor->isAdmin()) {
            return ['unrestricted' => true, 'warehouse_ids' => []];
        }
        if ($actor->isRegionalDirector()) {
            return ['unrestricted' => false, 'warehouse_ids' => $this->inventory->findWarehouseIdsByRegion($actor->getRegion())];
        }
        return ['unrestricted' => false, 'warehouse_ids' => $actor->getAssignedWarehouseIds()];
    }
}
