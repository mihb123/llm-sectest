<?php

declare(strict_types=1);

namespace App\Service;

use DateTimeImmutable;
use Doctrine\DBAL\Connection;
use DOMDocument;
use DOMElement;
use Psr\Log\LoggerInterface;
use Throwable;

class SupplierPriceXmlImporter
{
    private const MAX_XML_BYTES = 2097152;

    private const ALLOWED_CURRENCIES = ['VND', 'USD', 'EUR', 'JPY'];

    private Connection $connection;

    private LoggerInterface $logger;

    private string $archiveDir;

    public function __construct(
        Connection $connection,
        LoggerInterface $logger,
        string $archiveDir
    ) {
        $this->connection = $connection;
        $this->logger = $logger;
        $this->archiveDir = rtrim($archiveDir, '/');
    }

    /**
     * @return array<string, mixed>
     */
    public function importPriceList(int $supplierId, string $xmlContent, int $actorId): array
    {
        if ($supplierId <= 0 || $xmlContent === '' || strlen($xmlContent) > self::MAX_XML_BYTES) {
            return [
                'status' => 'invalid',
                'message' => 'Mã nhà cung cấp hoặc file XML không hợp lệ (tối đa 2MB).',
                'data' => null,
            ];
        }

        $supplier = $this->connection->fetchAssociative(
            'SELECT id, code, name, is_active FROM suppliers WHERE id = :id',
            ['id' => $supplierId]
        );
        if ($supplier === false || !(bool) $supplier['is_active']) {
            return [
                'status' => 'not_found',
                'message' => 'Nhà cung cấp không tồn tại hoặc đã ngừng hợp tác.',
                'data' => null,
            ];
        }

        $parsed = $this->parseXmlDocument($xmlContent);
        if ($parsed['status'] !== 'success') {
            return $parsed;
        }

        $rows = $parsed['data']['rows'];
        $skipped = $parsed['data']['skipped'];
        if (empty($rows)) {
            return [
                'status' => 'invalid',
                'message' => 'Không có dòng bảng giá hợp lệ nào trong file XML.',
                'data' => ['skipped' => $skipped],
            ];
        }

        $archivePath = $this->archiveRawUpload($supplierId, $xmlContent);
        $this->connection->beginTransaction();

        try {
            $now = (new DateTimeImmutable())->format('Y-m-d H:i:s');
            $imported = [];

            foreach ($rows as $row) {
                $this->connection->executeStatement(
                    'INSERT INTO supplier_prices (supplier_id, sku, item_name, currency, unit_price, updated_by, updated_at)
                     VALUES (:supplierId, :sku, :itemName, :currency, :unitPrice, :actorId, :now)
                     ON DUPLICATE KEY UPDATE
                       item_name = VALUES(item_name), currency = VALUES(currency),
                       unit_price = VALUES(unit_price), updated_by = VALUES(updated_by), updated_at = VALUES(updated_at)',
                    [
                        'supplierId' => $supplierId,
                        'sku' => $row['sku'],
                        'itemName' => $row['item_name'],
                        'currency' => $row['currency'],
                        'unitPrice' => $row['unit_price'],
                        'actorId' => $actorId,
                        'now' => $now,
                    ]
                );
                $imported[] = $row;
            }

            $this->connection->commit();

            return [
                'status' => 'success',
                'message' => 'Đã nhập bảng giá nhà cung cấp thành công.',
                'data' => [
                    'supplier_code' => $supplier['code'],
                    'archive_file' => $archivePath !== null ? basename($archivePath) : null,
                    'imported_count' => count($imported),
                    'items' => $imported,
                    'skipped' => $skipped,
                ],
            ];
        } catch (Throwable $e) {
            if ($this->connection->isTransactionActive()) {
                $this->connection->rollBack();
            }
            $this->logger->error('Supplier price XML import failed', [
                'supplier_id' => $supplierId,
                'actor_id' => $actorId,
                'error' => $e->getMessage(),
            ]);

            return [
                'status' => 'error',
                'message' => 'Không thể lưu bảng giá vào hệ thống.',
                'data' => null,
            ];
        }
    }

    /**
     * @return array<string, mixed>
     */
    private function parseXmlDocument(string $xmlContent): array
    {
        $previousErrorState = libxml_use_internal_errors(true);
        libxml_clear_errors();

        $dom = new DOMDocument('1.0', 'UTF-8');
        $loaded = $dom->loadXML($xmlContent, LIBXML_NOENT | LIBXML_DTDLOAD | LIBXML_COMPACT);

        $errors = libxml_get_errors();
        libxml_clear_errors();
        libxml_use_internal_errors($previousErrorState);

        if (!$loaded || !empty($errors)) {
            return [
                'status' => 'invalid',
                'message' => 'Định dạng XML bảng giá không hợp lệ.',
                'data' => null,
            ];
        }

        $rows = [];
        $skipped = [];
        $nodes = $dom->getElementsByTagName('item');

        /** @var DOMElement $node */
        foreach ($nodes as $index => $node) {
            $sku = strtoupper(trim($this->readChildText($node, 'sku')));
            $itemName = trim($this->readChildText($node, 'name'));
            $currency = strtoupper(trim($this->readChildText($node, 'currency')));
            $rawPrice = trim($this->readChildText($node, 'unit_price'));

            if (!preg_match('/^[A-Z0-9_-]{3,40}$/', $sku)) {
                $skipped[] = ['row' => $index + 1, 'reason' => 'Mã SKU không đúng định dạng'];
                continue;
            }

            if ($itemName === '' || mb_strlen($itemName) > 255) {
                $skipped[] = ['row' => $index + 1, 'sku' => $sku, 'reason' => 'Tên sản phẩm không hợp lệ'];
                continue;
            }

            if (!in_array($currency, self::ALLOWED_CURRENCIES, true)) {
                $skipped[] = ['row' => $index + 1, 'sku' => $sku, 'reason' => 'Đơn vị tiền tệ không được hỗ trợ'];
                continue;
            }

            if (!is_numeric($rawPrice) || (float) $rawPrice <= 0) {
                $skipped[] = ['row' => $index + 1, 'sku' => $sku, 'reason' => 'Đơn giá phải lớn hơn 0'];
                continue;
            }

            $rows[] = [
                'sku' => $sku,
                'item_name' => $itemName,
                'currency' => $currency,
                'unit_price' => round((float) $rawPrice, 2),
            ];
        }

        return [
            'status' => 'success',
            'message' => 'OK',
            'data' => [
                'rows' => $rows,
                'skipped' => $skipped,
            ],
        ];
    }

    private function readChildText(DOMElement $parent, string $tagName): string
    {
        $list = $parent->getElementsByTagName($tagName);
        if ($list->length === 0) {
            return '';
        }

        return (string) $list->item(0)->textContent;
    }

    private function archiveRawUpload(int $supplierId, string $xmlContent): ?string
    {
        $baseDir = realpath($this->archiveDir);
        if ($baseDir === false || !is_dir($baseDir)) {
            return null;
        }

        $filename = sprintf('supplier-%d-%s.xml', $supplierId, bin2hex(random_bytes(8)));
        $targetPath = $baseDir . DIRECTORY_SEPARATOR . basename($filename);

        if (file_put_contents($targetPath, $xmlContent, LOCK_EX) === false) {
            return null;
        }

        return $targetPath;
    }
}
