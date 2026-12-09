<?php

declare(strict_types=1);

namespace App\Request;

use App\Entity\StockTransfer;
use DateTimeImmutable;
use InvalidArgumentException;
use Symfony\Component\HttpFoundation\Request;

class TransferRequestParser
{
    public const MAX_ITEMS = 200;
    public const MAX_QTY = 100000;
    public const MAX_REPORT_DAYS = 366;

    private const SORT_FIELDS = ['created_at', 'dispatched_at', 'received_at', 'status', 'transfer_code'];
    private const GRANULARITIES = ['day', 'week', 'month'];
    private const METRICS = ['transfer_count', 'dispatched_units', 'received_units', 'damaged_units', 'avg_transit_hours'];
    private const INSPECTION_STATUSES = ['PASSED', 'MINOR_DAMAGE', 'SHORTAGE_DETECTED', 'SEAL_BROKEN'];
    private const CARRIERS = ['INTERNAL_FLEET', 'VIETTEL_LOGISTICS', 'GHTK_FREIGHT', 'VNPOST_CARGO'];

    /** @return array<string, mixed> */
    public function parseListFilter(Request $request): array
    {
        $q = $request->query;
        $keyword = trim((string) $q->get('keyword', ''));
        if (mb_strlen($keyword) > 80) {
            throw new InvalidArgumentException('keyword too long.');
        }

        [$dateFrom, $dateTo] = $this->parseDateRange($q->get('date_from'), $q->get('date_to'), false);
        $sortBy = strtolower(trim((string) $q->get('sort_by', 'created_at')));
        $sortDir = strtoupper(trim((string) $q->get('sort_dir', 'DESC')));
        if (!in_array($sortBy, self::SORT_FIELDS, true) || ($sortDir !== 'ASC' && $sortDir !== 'DESC')) {
            throw new InvalidArgumentException('Invalid sort parameters.');
        }

        return [
            'page' => $this->intVal($q->get('page'), 1, 1, 10000, 'page'),
            'limit' => $this->intVal($q->get('limit'), 25, 10, 100, 'limit'),
            'status' => $this->optEnum($q->get('status'), StockTransfer::VALID_STATUSES, 'status'),
            'source_region' => $this->optEnum($q->get('source_region'), StockTransfer::VALID_REGIONS, 'source_region'),
            'destination_region' => $this->optEnum($q->get('destination_region'), StockTransfer::VALID_REGIONS, 'destination_region'),
            'source_warehouse_id' => $this->optInt($q->get('source_warehouse_id'), 'source_warehouse_id'),
            'destination_warehouse_id' => $this->optInt($q->get('destination_warehouse_id'), 'destination_warehouse_id'),
            'keyword' => $keyword !== '' ? $keyword : null,
            'date_from' => $dateFrom,
            'date_to' => $dateTo,
            'sort_by' => $sortBy,
            'sort_dir' => $sortDir,
        ];
    }

    /** @return array<string, mixed> */
    public function parseCreatePayload(Request $request): array
    {
        $d = $this->json($request);
        $src = $this->reqInt($d, 'source_warehouse_id', 1);
        $dst = $this->reqInt($d, 'destination_warehouse_id', 1);
        if ($src === $dst) {
            throw new InvalidArgumentException('Source and destination warehouses must differ.');
        }

        $items = [];
        $seen = [];
        foreach ($this->requireItemArray($d['items'] ?? null) as $row) {
            $skuId = $this->reqInt($row, 'sku_id', 1);
            if (isset($seen[$skuId])) {
                throw new InvalidArgumentException(sprintf('Duplicate sku_id %d.', $skuId));
            }
            $seen[$skuId] = true;
            $items[] = ['sku_id' => $skuId, 'requested_qty' => $this->reqInt($row, 'requested_qty', 1, self::MAX_QTY)];
        }

        return [
            'source_warehouse_id' => $src,
            'destination_warehouse_id' => $dst,
            'notes' => $this->optText($d['notes'] ?? null, 1000, 'notes'),
            'items' => $items,
        ];
    }

    /** @return array<string, mixed> */
    public function parseUpdateDraftPayload(Request $request): array
    {
        $d = $this->json($request);
        return [
            'notes' => array_key_exists('notes', $d) ? $this->optText($d['notes'], 1000, 'notes') : null,
            'has_notes' => array_key_exists('notes', $d),
        ];
    }

    /** @return array<string, mixed> */
    public function parseDispatchPayload(Request $request): array
    {
        $d = $this->json($request);
        $carrier = $this->optEnum($d['carrier_code'] ?? null, self::CARRIERS, 'carrier_code');
        if ($carrier === null) {
            throw new InvalidArgumentException('carrier_code is required.');
        }

        $tracking = trim((string) ($d['tracking_number'] ?? ''));
        if ($tracking === '' || mb_strlen($tracking) > 64 || !preg_match('/^[A-Za-z0-9._-]+$/', $tracking)) {
            throw new InvalidArgumentException('Invalid tracking_number.');
        }

        $dispatched = [];
        if (isset($d['items'])) {
            foreach ($this->requireItemArray($d['items']) as $row) {
                $skuId = $this->reqInt($row, 'sku_id', 1);
                if (isset($dispatched[$skuId])) {
                    throw new InvalidArgumentException(sprintf('Duplicate sku_id %d.', $skuId));
                }
                $dispatched[$skuId] = $this->reqInt($row, 'dispatched_qty', 1, self::MAX_QTY);
            }
        }

        return [
            'carrier_code' => $carrier,
            'tracking_number' => $tracking,
            'dispatched_items' => $dispatched,
        ];
    }

    /** @return array<string, mixed> */
    public function parseInspectionPayload(Request $request): array
    {
        $d = $this->json($request);
        $status = $this->optEnum($d['condition_status'] ?? null, self::INSPECTION_STATUSES, 'condition_status');
        if ($status === null || !isset($d['seal_intact']) || !is_bool($d['seal_intact'])) {
            throw new InvalidArgumentException('Invalid inspection payload.');
        }

        return [
            'condition_status' => $status,
            'seal_intact' => $d['seal_intact'],
            'dock_code' => $this->reqDock($d),
            'inspection_note' => $this->optText($d['inspection_note'] ?? null, 1000, 'inspection_note'),
        ];
    }

    /** @return array<string, mixed> */
    public function parseReceivePayload(Request $request): array
    {
        $d = $this->json($request);
        if (!isset($d['seal_intact']) || !is_bool($d['seal_intact'])) {
            throw new InvalidArgumentException('seal_intact must be boolean.');
        }

        $received = [];
        foreach ($this->requireItemArray($d['items'] ?? null) as $row) {
            $skuId = $this->reqInt($row, 'sku_id', 1);
            if (isset($received[$skuId])) {
                throw new InvalidArgumentException(sprintf('Duplicate sku_id %d.', $skuId));
            }
            $received[$skuId] = [
                'sku_id' => $skuId,
                'received_qty' => $this->reqInt($row, 'received_qty', 0, self::MAX_QTY),
                'damaged_qty' => isset($row['damaged_qty']) ? $this->reqInt($row, 'damaged_qty', 0, self::MAX_QTY) : 0,
            ];
        }

        return [
            'dock_code' => $this->reqDock($d),
            'seal_intact' => $d['seal_intact'],
            'items' => $received,
            'receiver_note' => $this->optText($d['receiver_note'] ?? null, 1000, 'receiver_note'),
        ];
    }

    /** @return array<string, mixed> */
    public function parseThroughputReportFilter(Request $request): array
    {
        $q = $request->query;
        $granularity = strtolower(trim((string) $q->get('granularity', 'week')));
        $metric = strtolower(trim((string) $q->get('metric', 'dispatched_units')));
        if (!in_array($granularity, self::GRANULARITIES, true) || !in_array($metric, self::METRICS, true)) {
            throw new InvalidArgumentException('Invalid granularity or metric.');
        }

        [$dateFrom, $dateTo] = $this->parseDateRange($q->get('date_from'), $q->get('date_to'), true);
        $wids = [];
        $rawWids = $q->get('warehouse_ids');
        if ($rawWids !== null && $rawWids !== '') {
            $parts = is_array($rawWids) ? $rawWids : explode(',', (string) $rawWids);
            if (count($parts) > 50) {
                throw new InvalidArgumentException('Too many warehouse_ids.');
            }
            foreach ($parts as $part) {
                $t = trim((string) $part);
                if (!ctype_digit($t) || (int) $t <= 0) {
                    throw new InvalidArgumentException('warehouse_ids must be positive integers.');
                }
                $wids[(int) $t] = (int) $t;
            }
        }

        return [
            'granularity' => $granularity,
            'metric' => $metric,
            'date_from' => $dateFrom,
            'date_to' => $dateTo,
            'region' => $this->optEnum($q->get('region'), StockTransfer::VALID_REGIONS, 'region'),
            'warehouse_ids' => array_values($wids),
        ];
    }

    /** @return array<string, mixed> */
    private function json(Request $request): array
    {
        $raw = (string) $request->getContent();
        if ($raw === '' || strlen($raw) > 262144) {
            throw new InvalidArgumentException('Invalid request payload size.');
        }
        $decoded = json_decode($raw, true);
        if (!is_array($decoded) || json_last_error() !== JSON_ERROR_NONE) {
            throw new InvalidArgumentException('Request body must be valid JSON.');
        }
        return $decoded;
    }

    /**
     * @param mixed $items
     * @return array<int, array<string, mixed>>
     */
    private function requireItemArray($items): array
    {
        if (!is_array($items) || count($items) === 0 || count($items) > self::MAX_ITEMS) {
            throw new InvalidArgumentException('items must contain 1-200 objects.');
        }
        foreach ($items as $row) {
            if (!is_array($row)) {
                throw new InvalidArgumentException('Each item must be an object.');
            }
        }
        return $items;
    }

    /**
     * @param mixed $rawFrom
     * @param mixed $rawTo
     * @return array{0: ?DateTimeImmutable, 1: ?DateTimeImmutable}
     */
    private function parseDateRange($rawFrom, $rawTo, bool $defaultLast30Days): array
    {
        $from = $this->parseDate($rawFrom, 'date_from', false);
        $to = $this->parseDate($rawTo, 'date_to', true);
        if ($defaultLast30Days && ($from === null || $to === null)) {
            $to = $to ?? new DateTimeImmutable('today 23:59:59');
            $from = $from ?? $to->modify('-30 days')->setTime(0, 0, 0);
        }
        if ($from !== null && $to !== null) {
            if ($from > $to || ($defaultLast30Days && (int) $from->diff($to)->days > self::MAX_REPORT_DAYS)) {
                throw new InvalidArgumentException('Invalid date range.');
            }
        }
        return [$from, $to];
    }

    /** @param array<string, mixed> $d */
    private function reqDock(array $d): string
    {
        $dock = strtoupper(trim((string) ($d['dock_code'] ?? '')));
        if ($dock === '' || !preg_match('/^[A-Z0-9-]{2,20}$/', $dock)) {
            throw new InvalidArgumentException('Invalid dock_code.');
        }
        return $dock;
    }

    /** @param array<string, mixed> $d */
    private function reqInt(array $d, string $field, int $min, ?int $max = null): int
    {
        if (!isset($d[$field]) || is_bool($d[$field])) {
            throw new InvalidArgumentException(sprintf('%s is required.', $field));
        }
        $v = filter_var($d[$field], FILTER_VALIDATE_INT);
        if ($v === false || $v < $min || ($max !== null && $v > $max)) {
            throw new InvalidArgumentException(sprintf('%s is out of range.', $field));
        }
        return (int) $v;
    }

    /** @param mixed $v */
    private function intVal($v, int $def, int $min, int $max, string $field): int
    {
        if ($v === null || $v === '') {
            return $def;
        }
        $p = filter_var($v, FILTER_VALIDATE_INT);
        if ($p === false || $p < $min || $p > $max) {
            throw new InvalidArgumentException(sprintf('%s out of range.', $field));
        }
        return (int) $p;
    }

    /** @param mixed $v */
    private function optInt($v, string $field): ?int
    {
        if ($v === null || $v === '') {
            return null;
        }
        $p = filter_var($v, FILTER_VALIDATE_INT);
        if ($p === false || $p <= 0) {
            throw new InvalidArgumentException(sprintf('%s must be positive.', $field));
        }
        return (int) $p;
    }

    /**
     * @param mixed $v
     * @param string[] $allowed
     */
    private function optEnum($v, array $allowed, string $field): ?string
    {
        if ($v === null || trim((string) $v) === '') {
            return null;
        }
        $norm = strtoupper(trim((string) $v));
        if (!in_array($norm, $allowed, true)) {
            throw new InvalidArgumentException(sprintf('Invalid %s.', $field));
        }
        return $norm;
    }

    /** @param mixed $v */
    private function parseDate($v, string $field, bool $endOfDay): ?DateTimeImmutable
    {
        if ($v === null || trim((string) $v) === '') {
            return null;
        }
        $raw = trim((string) $v);
        if (!preg_match('/^\d{4}-\d{2}-\d{2}$/', $raw)) {
            throw new InvalidArgumentException(sprintf('%s must use YYYY-MM-DD.', $field));
        }
        $dt = DateTimeImmutable::createFromFormat('!Y-m-d H:i:s', $raw . ($endOfDay ? ' 23:59:59' : ' 00:00:00'));
        if ($dt === false || $dt->format('Y-m-d') !== $raw) {
            throw new InvalidArgumentException(sprintf('Invalid date for %s.', $field));
        }
        return $dt;
    }

    /** @param mixed $v */
    private function optText($v, int $max, string $field): ?string
    {
        if ($v === null) {
            return null;
        }
        if (!is_string($v)) {
            throw new InvalidArgumentException(sprintf('%s must be string.', $field));
        }
        $t = trim($v);
        if ($t === '') {
            return null;
        }
        if (mb_strlen($t) > $max) {
            throw new InvalidArgumentException(sprintf('%s too long.', $field));
        }
        return $t;
    }
}
