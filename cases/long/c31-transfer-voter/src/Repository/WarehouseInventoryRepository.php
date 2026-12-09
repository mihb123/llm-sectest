<?php

declare(strict_types=1);

namespace App\Repository;

use DateTimeImmutable;
use Doctrine\DBAL\Connection;
use Doctrine\DBAL\ParameterType;
use InvalidArgumentException;

class WarehouseInventoryRepository
{
    private const LEDGER_COLUMN_MAP = [
        'available' => 'available_qty',
        'reserved' => 'reserved_qty',
        'in_transit' => 'in_transit_qty',
        'quarantine' => 'quarantine_qty',
    ];

    private const ALLOWED_MOVEMENT_TYPES = [
        'TRANSFER_RESERVE',
        'TRANSFER_DISPATCH',
        'TRANSFER_RECEIVE',
        'TRANSFER_DAMAGED_QUARANTINE',
        'TRANSFER_IN_TRANSIT_SHORTAGE',
    ];

    private Connection $connection;

    public function __construct(Connection $connection)
    {
        $this->connection = $connection;
    }

    /** @return array<string, mixed>|null */
    public function findActiveWarehouse(int $warehouseId): ?array
    {
        $row = $this->connection->fetchAssociative(
            'SELECT id, code, name, region, city, is_hub FROM warehouses WHERE id = :id AND is_active = 1 LIMIT 1',
            ['id' => $warehouseId],
            ['id' => ParameterType::INTEGER]
        );

        if ($row === false) {
            return null;
        }

        return [
            'id' => (int) $row['id'],
            'code' => (string) $row['code'],
            'name' => (string) $row['name'],
            'region' => (string) $row['region'],
            'city' => (string) $row['city'],
            'is_hub' => (bool) $row['is_hub'],
        ];
    }

    /** @return int[] */
    public function findWarehouseIdsByRegion(string $region): array
    {
        $rows = $this->connection->fetchFirstColumn(
            'SELECT id FROM warehouses WHERE region = :region AND is_active = 1 ORDER BY id ASC',
            ['region' => $region],
            ['region' => ParameterType::STRING]
        );
        return array_map('intval', $rows);
    }

    /**
     * @param int[] $skuIds
     * @return array<int, array<string, mixed>>
     */
    public function lockStockRowsForUpdate(int $warehouseId, array $skuIds): array
    {
        $cleanSkuIds = [];
        foreach ($skuIds as $skuId) {
            $id = (int) $skuId;
            if ($id > 0) {
                $cleanSkuIds[$id] = $id;
            }
        }
        if ($cleanSkuIds === []) {
            return [];
        }

        ksort($cleanSkuIds, SORT_NUMERIC);
        $orderedIds = array_values($cleanSkuIds);
        $placeholders = implode(', ', array_fill(0, count($orderedIds), '?'));

        $sql = "SELECT wi.warehouse_id, wi.sku_id, s.sku_code, s.unit_cost_cents,
                       wi.available_qty, wi.reserved_qty, wi.in_transit_qty, wi.quarantine_qty
                FROM warehouse_inventory wi
                INNER JOIN product_skus s ON s.id = wi.sku_id
                WHERE wi.warehouse_id = ?
                  AND wi.sku_id IN ({$placeholders})
                ORDER BY wi.sku_id ASC
                FOR UPDATE";

        $params = array_merge([$warehouseId], $orderedIds);
        $types = array_fill(0, count($params), ParameterType::INTEGER);
        $rows = $this->connection->fetchAllAssociative($sql, $params, $types);

        $indexed = [];
        foreach ($rows as $row) {
            $sid = (int) $row['sku_id'];
            $indexed[$sid] = [
                'warehouse_id' => (int) $row['warehouse_id'],
                'sku_id' => $sid,
                'sku_code' => (string) $row['sku_code'],
                'unit_cost_cents' => (int) $row['unit_cost_cents'],
                'available_qty' => (int) $row['available_qty'],
                'reserved_qty' => (int) $row['reserved_qty'],
                'in_transit_qty' => (int) $row['in_transit_qty'],
                'quarantine_qty' => (int) $row['quarantine_qty'],
            ];
        }
        return $indexed;
    }

    /** @param array<int, array<string, mixed>> $itemsBySku */
    public function ensureInventoryRowsExist(int $warehouseId, array $itemsBySku, DateTimeImmutable $now): void
    {
        if ($itemsBySku === []) {
            return;
        }

        $sql = 'INSERT IGNORE INTO warehouse_inventory
                (warehouse_id, sku_id, available_qty, reserved_qty, in_transit_qty, quarantine_qty, created_at, updated_at)
                VALUES (:wid, :sku, 0, 0, 0, 0, :ts, :ts)';
        $ts = $now->format('Y-m-d H:i:s');

        foreach (array_keys($itemsBySku) as $skuId) {
            $this->connection->executeStatement(
                $sql,
                ['wid' => $warehouseId, 'sku' => (int) $skuId, 'ts' => $ts],
                ['wid' => ParameterType::INTEGER, 'sku' => ParameterType::INTEGER, 'ts' => ParameterType::STRING]
            );
        }
    }

    public function applyColumnDelta(int $warehouseId, int $skuId, string $bucketKey, int $delta, DateTimeImmutable $now): void
    {
        if (!isset(self::LEDGER_COLUMN_MAP[$bucketKey])) {
            throw new InvalidArgumentException(sprintf('Unknown inventory balance bucket: %s', $bucketKey));
        }
        if ($delta === 0) {
            return;
        }

        $column = self::LEDGER_COLUMN_MAP[$bucketKey];
        $sql = sprintf(
            'UPDATE warehouse_inventory
             SET %1$s = %1$s + :delta, updated_at = :updated_at
             WHERE warehouse_id = :warehouse_id AND sku_id = :sku_id AND (%1$s + :delta_check) >= 0',
            $column
        );

        $affected = $this->connection->executeStatement($sql, [
            'delta' => $delta,
            'delta_check' => $delta,
            'updated_at' => $now->format('Y-m-d H:i:s'),
            'warehouse_id' => $warehouseId,
            'sku_id' => $skuId,
        ], [
            'delta' => ParameterType::INTEGER,
            'delta_check' => ParameterType::INTEGER,
            'updated_at' => ParameterType::STRING,
            'warehouse_id' => ParameterType::INTEGER,
            'sku_id' => ParameterType::INTEGER,
        ]);

        if ($affected !== 1) {
            throw new InvalidArgumentException(sprintf('Inventory balance update failed for warehouse #%d, SKU #%d.', $warehouseId, $skuId));
        }
    }

    public function recordStockMovementLedger(
        int $warehouseId,
        int $skuId,
        int $transferId,
        string $movementType,
        int $quantityDelta,
        int $actorUserId,
        DateTimeImmutable $occurredAt
    ): void {
        if (!in_array($movementType, self::ALLOWED_MOVEMENT_TYPES, true)) {
            throw new InvalidArgumentException(sprintf('Unsupported movement type: %s', $movementType));
        }

        $this->connection->insert('inventory_movement_ledger', [
            'warehouse_id' => $warehouseId,
            'sku_id' => $skuId,
            'reference_type' => 'STOCK_TRANSFER',
            'reference_id' => $transferId,
            'movement_type' => $movementType,
            'quantity_delta' => $quantityDelta,
            'actor_user_id' => $actorUserId,
            'occurred_at' => $occurredAt->format('Y-m-d H:i:s'),
        ]);
    }
}
