<?php

declare(strict_types=1);

namespace App\Repository;

use App\Entity\StockTransfer;
use DateTimeImmutable;
use Doctrine\DBAL\Connection;
use Doctrine\DBAL\ParameterType;
use InvalidArgumentException;

class StockTransferRepository
{
    private const SORT_COLUMN_MAP = [
        'created_at' => 't.created_at',
        'dispatched_at' => 't.dispatched_at',
        'received_at' => 't.received_at',
        'status' => 't.status',
        'transfer_code' => 't.transfer_code',
    ];

    private const GRANULARITY_SQL_MAP = [
        'day' => "DATE_FORMAT(t.dispatched_at, '%Y-%m-%d')",
        'week' => "DATE_FORMAT(t.dispatched_at, '%x-W%v')",
        'month' => "DATE_FORMAT(t.dispatched_at, '%Y-%m')",
    ];

    private const METRIC_SQL_MAP = [
        'transfer_count' => 'COUNT(DISTINCT t.id)',
        'dispatched_units' => 'COALESCE(SUM(ti.dispatched_qty), 0)',
        'received_units' => 'COALESCE(SUM(ti.received_qty), 0)',
        'damaged_units' => 'COALESCE(SUM(ti.damaged_qty), 0)',
        'avg_transit_hours' => 'ROUND(COALESCE(AVG(TIMESTAMPDIFF(HOUR, t.dispatched_at, t.received_at)), 0), 2)',
    ];

    private Connection $connection;

    public function __construct(Connection $connection)
    {
        $this->connection = $connection;
    }

    public function findById(int $id): ?StockTransfer
    {
        $row = $this->connection->fetchAssociative('SELECT * FROM stock_transfers WHERE id = :id LIMIT 1', ['id' => $id], ['id' => ParameterType::INTEGER]);
        return $row === false ? null : StockTransfer::fromDatabaseRow($row, $this->fetchItems($id));
    }

    public function findByIdForUpdate(int $id): ?StockTransfer
    {
        $row = $this->connection->fetchAssociative('SELECT * FROM stock_transfers WHERE id = :id LIMIT 1 FOR UPDATE', ['id' => $id], ['id' => ParameterType::INTEGER]);
        return $row === false ? null : StockTransfer::fromDatabaseRow($row, $this->fetchItems($id));
    }

    /**
     * @param array<string, mixed> $filters
     * @param int[] $allowedWarehouseIds
     * @return array<string, mixed>
     */
    public function searchTransfers(array $filters, array $allowedWarehouseIds, bool $unrestrictedScope): array
    {
        $where = ['1 = 1'];
        $params = [];
        $types = [];

        if (!$unrestrictedScope) {
            $where[] = '(t.source_warehouse_id IN (:allowed_wids) OR t.destination_warehouse_id IN (:allowed_wids))';
            $params['allowed_wids'] = array_values(array_map('intval', $allowedWarehouseIds));
            $types['allowed_wids'] = Connection::PARAM_INT_ARRAY;
        }

        foreach (['status' => 't.status', 'source_region' => 't.source_region', 'destination_region' => 't.destination_region'] as $k => $col) {
            if ($filters[$k] !== null) {
                $where[] = "{$col} = :{$k}";
                $params[$k] = (string) $filters[$k];
                $types[$k] = ParameterType::STRING;
            }
        }
        foreach (['source_warehouse_id' => 't.source_warehouse_id', 'destination_warehouse_id' => 't.destination_warehouse_id'] as $k => $col) {
            if ($filters[$k] !== null) {
                $where[] = "{$col} = :{$k}";
                $params[$k] = (int) $filters[$k];
                $types[$k] = ParameterType::INTEGER;
            }
        }
        if ($filters['keyword'] !== null) {
            $escaped = addcslashes((string) $filters['keyword'], '%_\\');
            $where[] = "(t.transfer_code LIKE :keyword ESCAPE '\\\\' OR t.tracking_number LIKE :keyword ESCAPE '\\\\')";
            $params['keyword'] = '%' . $escaped . '%';
            $types['keyword'] = ParameterType::STRING;
        }
        if ($filters['date_from'] instanceof DateTimeImmutable) {
            $where[] = 't.created_at >= :date_from';
            $params['date_from'] = $filters['date_from']->format('Y-m-d H:i:s');
            $types['date_from'] = ParameterType::STRING;
        }
        if ($filters['date_to'] instanceof DateTimeImmutable) {
            $where[] = 't.created_at <= :date_to';
            $params['date_to'] = $filters['date_to']->format('Y-m-d H:i:s');
            $types['date_to'] = ParameterType::STRING;
        }

        $whereSql = implode(' AND ', $where);
        $orderColumn = self::SORT_COLUMN_MAP[$filters['sort_by']] ?? 't.created_at';
        $orderDirection = strtoupper((string) $filters['sort_dir']) === 'ASC' ? 'ASC' : 'DESC';

        $total = (int) $this->connection->fetchOne("SELECT COUNT(*) FROM stock_transfers t WHERE {$whereSql}", $params, $types);
        $page = max(1, (int) $filters['page']);
        $limit = max(1, min(100, (int) $filters['limit']));
        $offset = ($page - 1) * $limit;

        $listSql = "SELECT t.id, t.transfer_code, t.source_warehouse_id, t.source_region,
                t.destination_warehouse_id, t.destination_region, t.status,
                t.carrier_code, t.tracking_number, t.dispatched_at, t.received_at, t.created_at,
                sw.code AS source_warehouse_code, dw.code AS destination_warehouse_code
            FROM stock_transfers t
            INNER JOIN warehouses sw ON sw.id = t.source_warehouse_id
            INNER JOIN warehouses dw ON dw.id = t.destination_warehouse_id
            WHERE {$whereSql}
            ORDER BY {$orderColumn} {$orderDirection}, t.id DESC
            LIMIT :limit OFFSET :offset";

        $rows = $this->connection->fetchAllAssociative(
            $listSql,
            array_merge($params, ['limit' => $limit, 'offset' => $offset]),
            array_merge($types, ['limit' => ParameterType::INTEGER, 'offset' => ParameterType::INTEGER])
        );

        return [
            'items' => $rows,
            'pagination' => ['page' => $page, 'limit' => $limit, 'total' => $total, 'total_pages' => $total > 0 ? (int) ceil($total / $limit) : 0],
        ];
    }

    /**
     * @param array<string, mixed> $filters
     * @param int[] $allowedWarehouseIds
     * @return array<int, array<string, mixed>>
     */
    public function getInterRegionalThroughputReport(array $filters, array $allowedWarehouseIds, bool $unrestrictedScope): array
    {
        $granularityKey = (string) $filters['granularity'];
        $metricKey = (string) $filters['metric'];
        if (!isset(self::GRANULARITY_SQL_MAP[$granularityKey]) || !isset(self::METRIC_SQL_MAP[$metricKey])) {
            throw new InvalidArgumentException('Unsupported report granularity or metric.');
        }

        $bucketExpr = self::GRANULARITY_SQL_MAP[$granularityKey];
        $metricExpr = self::METRIC_SQL_MAP[$metricKey];

        $where = ['t.dispatched_at IS NOT NULL', 't.dispatched_at >= :date_from', 't.dispatched_at <= :date_to', 't.status IN (:statuses)'];
        $params = [
            'date_from' => $filters['date_from']->format('Y-m-d H:i:s'),
            'date_to' => $filters['date_to']->format('Y-m-d H:i:s'),
            'statuses' => [StockTransfer::STATUS_IN_TRANSIT, StockTransfer::STATUS_RECEIVED],
        ];
        $types = ['date_from' => ParameterType::STRING, 'date_to' => ParameterType::STRING, 'statuses' => Connection::PARAM_STR_ARRAY];

        if ($filters['region'] !== null) {
            $where[] = '(t.source_region = :region OR t.destination_region = :region)';
            $params['region'] = (string) $filters['region'];
            $types['region'] = ParameterType::STRING;
        }
        if (!$unrestrictedScope) {
            if ($allowedWarehouseIds === []) {
                return [];
            }
            $where[] = '(t.source_warehouse_id IN (:scope_wids) OR t.destination_warehouse_id IN (:scope_wids))';
            $params['scope_wids'] = array_values(array_map('intval', $allowedWarehouseIds));
            $types['scope_wids'] = Connection::PARAM_INT_ARRAY;
        }

        $sql = sprintf(
            'SELECT %1$s AS period_bucket, t.source_region, t.destination_region, %2$s AS metric_value
             FROM stock_transfers t
             INNER JOIN stock_transfer_items ti ON ti.transfer_id = t.id
             WHERE %3$s
             GROUP BY %1$s, t.source_region, t.destination_region
             ORDER BY period_bucket ASC, t.source_region ASC',
            $bucketExpr,
            $metricExpr,
            implode(' AND ', $where)
        );

        return $this->connection->fetchAllAssociative($sql, $params, $types);
    }

    /** @param array<string, mixed> $record */
    public function insertTransfer(array $record): int
    {
        $this->connection->insert('stock_transfers', $record);
        return (int) $this->connection->lastInsertId();
    }

    /** @param array<string, mixed> $fields */
    public function updateDraftHeader(int $transferId, array $fields): void
    {
        $this->connection->update('stock_transfers', $fields, ['id' => $transferId]);
    }

    /** @param array<int, array<string, mixed>> $items */
    public function replaceTransferItems(int $transferId, array $items): void
    {
        $this->connection->delete('stock_transfer_items', ['transfer_id' => $transferId]);
        foreach ($items as $item) {
            $this->connection->insert('stock_transfer_items', [
                'transfer_id' => $transferId,
                'sku_id' => (int) $item['sku_id'],
                'sku_code' => (string) $item['sku_code'],
                'requested_qty' => (int) $item['requested_qty'],
                'dispatched_qty' => (int) $item['dispatched_qty'],
                'received_qty' => (int) $item['received_qty'],
                'damaged_qty' => (int) $item['damaged_qty'],
                'unit_cost_cents' => (int) $item['unit_cost_cents'],
            ]);
        }
    }

    /** @param array<int, int> $dispatchedBySku */
    public function updateDispatchedItemQuantities(int $transferId, array $dispatchedBySku): void
    {
        $sql = 'UPDATE stock_transfer_items SET dispatched_qty = :qty WHERE transfer_id = :tid AND sku_id = :sku';
        foreach ($dispatchedBySku as $skuId => $qty) {
            $this->connection->executeStatement(
                $sql,
                ['qty' => (int) $qty, 'tid' => $transferId, 'sku' => (int) $skuId],
                ['qty' => ParameterType::INTEGER, 'tid' => ParameterType::INTEGER, 'sku' => ParameterType::INTEGER]
            );
        }
    }

    /** @param array<int, array<string, int>> $receivedBySku */
    public function updateReceivedItemQuantities(int $transferId, array $receivedBySku): void
    {
        $sql = 'UPDATE stock_transfer_items SET received_qty = :rec, damaged_qty = :dmg WHERE transfer_id = :tid AND sku_id = :sku';
        foreach ($receivedBySku as $skuId => $counts) {
            $this->connection->executeStatement(
                $sql,
                ['rec' => (int) $counts['received_qty'], 'dmg' => (int) $counts['damaged_qty'], 'tid' => $transferId, 'sku' => (int) $skuId],
                ['rec' => ParameterType::INTEGER, 'dmg' => ParameterType::INTEGER, 'tid' => ParameterType::INTEGER, 'sku' => ParameterType::INTEGER]
            );
        }
    }

    public function markDispatched(int $transferId, string $carrierCode, string $trackingNumber, int $actorUserId, DateTimeImmutable $now): void
    {
        $this->connection->update('stock_transfers', [
            'status' => StockTransfer::STATUS_IN_TRANSIT,
            'carrier_code' => $carrierCode,
            'tracking_number' => $trackingNumber,
            'dispatched_by_user_id' => $actorUserId,
            'dispatched_at' => $now->format('Y-m-d H:i:s'),
            'updated_at' => $now->format('Y-m-d H:i:s'),
        ], ['id' => $transferId]);
    }

    public function recordInspectionResult(int $transferId, string $dockCode, bool $sealIntact, string $conditionStatus, ?string $inspectionNote, DateTimeImmutable $now): void
    {
        $this->connection->update('stock_transfers', [
            'dock_code' => $dockCode,
            'seal_intact' => $sealIntact ? 1 : 0,
            'inspection_status' => $conditionStatus,
            'inspection_note' => $inspectionNote,
            'updated_at' => $now->format('Y-m-d H:i:s'),
        ], ['id' => $transferId]);
    }

    public function markReceived(int $transferId, string $dockCode, bool $sealIntact, int $actorUserId, ?string $receiverNote, DateTimeImmutable $now): void
    {
        $this->connection->update('stock_transfers', [
            'status' => StockTransfer::STATUS_RECEIVED,
            'dock_code' => $dockCode,
            'seal_intact' => $sealIntact ? 1 : 0,
            'received_by_user_id' => $actorUserId,
            'inspection_note' => $receiverNote,
            'received_at' => $now->format('Y-m-d H:i:s'),
            'updated_at' => $now->format('Y-m-d H:i:s'),
        ], ['id' => $transferId]);
    }

    /** @return array<int, array<string, mixed>> */
    private function fetchItems(int $transferId): array
    {
        return $this->connection->fetchAllAssociative(
            'SELECT sku_id, sku_code, requested_qty, dispatched_qty, received_qty, damaged_qty, unit_cost_cents
             FROM stock_transfer_items WHERE transfer_id = :tid ORDER BY sku_id ASC',
            ['tid' => $transferId],
            ['tid' => ParameterType::INTEGER]
        );
    }
}
