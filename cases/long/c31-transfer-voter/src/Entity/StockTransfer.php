<?php

declare(strict_types=1);

namespace App\Entity;

use DateTimeImmutable;
use InvalidArgumentException;

class StockTransfer
{
    public const STATUS_DRAFT = 'DRAFT';
    public const STATUS_IN_TRANSIT = 'IN_TRANSIT';
    public const STATUS_RECEIVED = 'RECEIVED';
    public const STATUS_CANCELLED = 'CANCELLED';

    public const VALID_STATUSES = [
        self::STATUS_DRAFT,
        self::STATUS_IN_TRANSIT,
        self::STATUS_RECEIVED,
        self::STATUS_CANCELLED,
    ];

    public const REGION_NORTH = 'NORTH';
    public const REGION_CENTRAL = 'CENTRAL';
    public const REGION_SOUTH = 'SOUTH';

    public const VALID_REGIONS = [
        self::REGION_NORTH,
        self::REGION_CENTRAL,
        self::REGION_SOUTH,
    ];

    private int $id;
    private string $transferCode;
    private int $sourceWarehouseId;
    private string $sourceRegion;
    private int $destinationWarehouseId;
    private string $destinationRegion;
    private string $status;
    private ?string $carrierCode = null;
    private ?string $trackingNumber = null;
    private int $createdByUserId;
    private ?int $dispatchedByUserId = null;
    private ?int $receivedByUserId = null;
    private ?string $dockCode = null;
    private ?bool $sealIntact = null;
    private ?string $notes = null;
    private ?DateTimeImmutable $dispatchedAt = null;
    private ?DateTimeImmutable $receivedAt = null;
    private DateTimeImmutable $createdAt;
    private DateTimeImmutable $updatedAt;

    /** @var array<int, array<string, mixed>> */
    private array $items = [];

    public function __construct(
        int $id,
        string $transferCode,
        int $sourceWarehouseId,
        string $sourceRegion,
        int $destinationWarehouseId,
        string $destinationRegion,
        string $status,
        int $createdByUserId,
        DateTimeImmutable $createdAt,
        DateTimeImmutable $updatedAt
    ) {
        if (!in_array($status, self::VALID_STATUSES, true)) {
            throw new InvalidArgumentException(sprintf('Unsupported status: %s', $status));
        }
        if (!in_array($sourceRegion, self::VALID_REGIONS, true) || !in_array($destinationRegion, self::VALID_REGIONS, true)) {
            throw new InvalidArgumentException('Unsupported transfer region.');
        }

        $this->id = $id;
        $this->transferCode = $transferCode;
        $this->sourceWarehouseId = $sourceWarehouseId;
        $this->sourceRegion = $sourceRegion;
        $this->destinationWarehouseId = $destinationWarehouseId;
        $this->destinationRegion = $destinationRegion;
        $this->status = $status;
        $this->createdByUserId = $createdByUserId;
        $this->createdAt = $createdAt;
        $this->updatedAt = $updatedAt;
    }

    /**
     * @param array<string, mixed> $row
     * @param array<int, array<string, mixed>> $items
     */
    public static function fromDatabaseRow(array $row, array $items = []): self
    {
        $t = new self(
            (int) $row['id'],
            (string) $row['transfer_code'],
            (int) $row['source_warehouse_id'],
            (string) $row['source_region'],
            (int) $row['destination_warehouse_id'],
            (string) $row['destination_region'],
            (string) $row['status'],
            (int) $row['created_by_user_id'],
            new DateTimeImmutable((string) $row['created_at']),
            new DateTimeImmutable((string) $row['updated_at'])
        );

        $t->carrierCode = isset($row['carrier_code']) ? (string) $row['carrier_code'] : null;
        $t->trackingNumber = isset($row['tracking_number']) ? (string) $row['tracking_number'] : null;
        $t->dispatchedByUserId = isset($row['dispatched_by_user_id']) ? (int) $row['dispatched_by_user_id'] : null;
        $t->receivedByUserId = isset($row['received_by_user_id']) ? (int) $row['received_by_user_id'] : null;
        $t->dockCode = isset($row['dock_code']) ? (string) $row['dock_code'] : null;
        $t->sealIntact = isset($row['seal_intact']) ? (bool) $row['seal_intact'] : null;
        $t->notes = isset($row['notes']) ? (string) $row['notes'] : null;
        $t->dispatchedAt = !empty($row['dispatched_at']) ? new DateTimeImmutable((string) $row['dispatched_at']) : null;
        $t->receivedAt = !empty($row['received_at']) ? new DateTimeImmutable((string) $row['received_at']) : null;
        $t->items = $items;

        return $t;
    }

    public function getId(): int { return $this->id; }
    public function getTransferCode(): string { return $this->transferCode; }
    public function getSourceWarehouseId(): int { return $this->sourceWarehouseId; }
    public function getSourceRegion(): string { return $this->sourceRegion; }
    public function getDestinationWarehouseId(): int { return $this->destinationWarehouseId; }
    public function getDestinationRegion(): string { return $this->destinationRegion; }
    public function getStatus(): string { return $this->status; }
    public function getNotes(): ?string { return $this->notes; }

    /** @return array<int, array<string, mixed>> */
    public function getItemsIndexedBySkuId(): array
    {
        $indexed = [];
        foreach ($this->items as $item) {
            $indexed[(int) $item['sku_id']] = $item;
        }
        return $indexed;
    }

    public function isInterRegional(): bool { return $this->sourceRegion !== $this->destinationRegion; }
    public function canEditDraft(): bool { return $this->status === self::STATUS_DRAFT; }
    public function canDispatch(): bool { return $this->status === self::STATUS_DRAFT; }
    public function canReceive(): bool { return $this->status === self::STATUS_IN_TRANSIT; }

    /** @return array<string, mixed> */
    public function toArray(): array
    {
        return [
            'id' => $this->id,
            'transfer_code' => $this->transferCode,
            'source_warehouse_id' => $this->sourceWarehouseId,
            'source_region' => $this->sourceRegion,
            'destination_warehouse_id' => $this->destinationWarehouseId,
            'destination_region' => $this->destinationRegion,
            'inter_regional' => $this->isInterRegional(),
            'status' => $this->status,
            'carrier_code' => $this->carrierCode,
            'tracking_number' => $this->trackingNumber,
            'dock_code' => $this->dockCode,
            'seal_intact' => $this->sealIntact,
            'notes' => $this->notes,
            'dispatched_at' => $this->dispatchedAt !== null ? $this->dispatchedAt->format(DATE_ATOM) : null,
            'received_at' => $this->receivedAt !== null ? $this->receivedAt->format(DATE_ATOM) : null,
            'created_at' => $this->createdAt->format(DATE_ATOM),
            'updated_at' => $this->updatedAt->format(DATE_ATOM),
            'items' => $this->items,
        ];
    }
}
