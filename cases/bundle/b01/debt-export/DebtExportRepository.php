<?php

declare(strict_types=1);

namespace App\Repository;

use App\Request\DebtExportRequest;
use DateTimeImmutable;
use Doctrine\DBAL\Connection;

class DebtExportRepository
{
    private const ALLOWED_STATUSES = ['pending', 'overdue', 'paid'];

    private const SORT_COLUMN_MAP = [
        'due_date' => 'd.due_date',
        'balance' => 'd.outstanding_amount',
        'dealer_code' => 'dl.code',
    ];

    private const MAX_EXPORT_ROWS = 10000;

    private Connection $connection;

    public function __construct(Connection $connection)
    {
        $this->connection = $connection;
    }

    /**
     * @return array<string, mixed>
     */
    public function exportReconciliationCsv(DebtExportRequest $request): array
    {
        if (!$request->authorize()) {
            return [
                'status' => 'forbidden',
                'message' => 'Bạn không có quyền xuất báo cáo đối soát công nợ.',
                'data' => null,
            ];
        }

        if (!$request->validate()) {
            return [
                'status' => 'invalid',
                'message' => 'Tham số lọc xuất công nợ không hợp lệ.',
                'data' => ['errors' => $request->getErrors()],
            ];
        }

        $rows = $this->fetchDebtRows($request);
        $csvContent = $this->buildCsvContent($rows);
        $filename = sprintf('debt-reconciliation-%s.csv', (new DateTimeImmutable())->format('Ymd'));

        return [
            'status' => 'success',
            'message' => 'Xuất bảng đối soát công nợ thành công.',
            'data' => [
                'filename' => $filename,
                'row_count' => count($rows),
                'content_type' => 'text/csv; charset=UTF-8',
                'csv' => $csvContent,
            ],
        ];
    }

    /**
     * @return array<int, array<string, mixed>>
     */
    public function fetchDebtRows(DebtExportRequest $request): array
    {
        $safeStatuses = array_values(array_intersect($request->getStatuses(), self::ALLOWED_STATUSES));
        if (empty($safeStatuses)) {
            return [];
        }

        $quotedStatuses = implode(', ', array_map(
            function (string $status): string {
                return (string) $this->connection->quote($status);
            },
            $safeStatuses
        ));

        $orderColumn = self::SORT_COLUMN_MAP[$request->getSortBy()] ?? self::SORT_COLUMN_MAP['due_date'];
        $orderDir = $request->getSortDir() === 'DESC' ? 'DESC' : 'ASC';

        $fromDate = DateTimeImmutable::createFromFormat('!Y-m-d', $request->getDateFrom());
        $toDate = DateTimeImmutable::createFromFormat('!Y-m-d', $request->getDateTo());
        if ($fromDate === false || $toDate === false) {
            return [];
        }

        $sql = "SELECT d.invoice_code, dl.code AS dealer_code, dl.name AS dealer_name, "
            . "dl.region, d.status, d.due_date, d.total_amount, d.paid_amount, d.outstanding_amount, d.note "
            . "FROM dealer_debts d "
            . "INNER JOIN dealers dl ON dl.id = d.dealer_id "
            . "WHERE d.deleted_at IS NULL "
            . "AND d.due_date >= :dateFrom AND d.due_date <= :dateTo "
            . "AND d.status IN ({$quotedStatuses}) ";

        $params = [
            'dateFrom' => $fromDate->format('Y-m-d') . ' 00:00:00',
            'dateTo' => $toDate->format('Y-m-d') . ' 23:59:59',
        ];

        $lockedRegion = $request->getLockedRegion();
        if ($lockedRegion !== null && $lockedRegion !== '') {
            $sql .= 'AND dl.region = :lockedRegion ';
            $params['lockedRegion'] = $lockedRegion;
        }

        $limit = self::MAX_EXPORT_ROWS;
        $sql .= "ORDER BY {$orderColumn} {$orderDir}, d.id ASC LIMIT {$limit}";

        return $this->connection->fetchAllAssociative($sql, $params);
    }

    /**
     * @param array<int, array<string, mixed>> $rows
     */
    private function buildCsvContent(array $rows): string
    {
        $stream = fopen('php://temp', 'r+');
        if ($stream === false) {
            return '';
        }

        fwrite($stream, "\xEF\xBB\xBF");
        fputcsv($stream, [
            'Invoice Code',
            'Dealer Code',
            'Dealer Name',
            'Region',
            'Status',
            'Due Date',
            'Total Amount',
            'Paid Amount',
            'Outstanding Amount',
            'Note',
        ]);

        foreach ($rows as $row) {
            fputcsv($stream, [
                $this->neutralizeFormulaCell((string) ($row['invoice_code'] ?? '')),
                $this->neutralizeFormulaCell((string) ($row['dealer_code'] ?? '')),
                $this->neutralizeFormulaCell((string) ($row['dealer_name'] ?? '')),
                $this->neutralizeFormulaCell((string) ($row['region'] ?? '')),
                $this->neutralizeFormulaCell((string) ($row['status'] ?? '')),
                $this->neutralizeFormulaCell((string) ($row['due_date'] ?? '')),
                number_format((float) ($row['total_amount'] ?? 0), 2, '.', ''),
                number_format((float) ($row['paid_amount'] ?? 0), 2, '.', ''),
                number_format((float) ($row['outstanding_amount'] ?? 0), 2, '.', ''),
                $this->neutralizeFormulaCell((string) ($row['note'] ?? '')),
            ]);
        }

        rewind($stream);
        $output = (string) stream_get_contents($stream);
        fclose($stream);

        return $output;
    }

    private function neutralizeFormulaCell(string $value): string
    {
        if ($value === '') {
            return '';
        }

        $trimmedLeft = ltrim($value, " \t\r\n");
        $firstChar = $value[0];
        $firstNonSpace = $trimmedLeft !== '' ? $trimmedLeft[0] : '';

        if (
            in_array($firstChar, ['=', '+', '-', '@', "\t", "\r"], true)
            || in_array($firstNonSpace, ['=', '+', '-', '@'], true)
        ) {
            return "'" . $value;
        }

        return $value;
    }
}
