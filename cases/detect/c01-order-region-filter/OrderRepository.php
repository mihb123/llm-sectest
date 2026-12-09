<?php

declare(strict_types=1);

namespace App\Repository;

use App\Entity\Order;
use DateTimeImmutable;
use Doctrine\Bundle\DoctrineBundle\Repository\ServiceEntityRepository;
use Doctrine\ORM\QueryBuilder;
use Doctrine\Persistence\ManagerRegistry;

class OrderRepository extends ServiceEntityRepository
{
    private const SORT_COLUMNS = [
        'created_at' => 'o.createdAt',
        'total_amount' => 'o.totalAmount',
        'order_code' => 'o.orderCode',
        'status' => 'o.status',
    ];

    private const ALLOWED_STATUSES = [
        'DRAFT',
        'PENDING',
        'CONFIRMED',
        'SHIPPING',
        'COMPLETED',
        'CANCELLED',
    ];

    public function __construct(ManagerRegistry $registry)
    {
        parent::__construct($registry, Order::class);
    }

    /**
     * @param array<string, mixed> $filters
     * @return array<string, mixed>
     */
    public function findPaginated(array $filters, ?string $lockedRegion): array
    {
        $page = max(1, (int) ($filters['page'] ?? 1));
        $limit = max(1, min(100, (int) ($filters['limit'] ?? 25)));
        $offset = ($page - 1) * $limit;

        $qb = $this->createQueryBuilder('o')
            ->select('o', 'w')
            ->leftJoin('o.warehouse', 'w');

        $this->applyFilters($qb, $filters, $lockedRegion);
        $this->applySorting($qb, $filters);

        $qb->setFirstResult($offset)
            ->setMaxResults($limit);

        $items = $qb->getQuery()->getResult();
        $total = $this->countFiltered($filters, $lockedRegion);

        return [
            'items' => array_map([$this, 'serializeRow'], $items),
            'pagination' => [
                'page' => $page,
                'limit' => $limit,
                'total' => $total,
                'total_pages' => (int) ceil($total / $limit),
            ],
        ];
    }

    /**
     * @param array<string, mixed> $filters
     */
    public function countFiltered(array $filters, ?string $lockedRegion): int
    {
        $qb = $this->createQueryBuilder('o')
            ->select('COUNT(o.id)');

        $this->applyFilters($qb, $filters, $lockedRegion);

        return (int) $qb->getQuery()->getSingleScalarResult();
    }

    /**
     * @param array<string, mixed> $filters
     * @return array<string, int>
     */
    public function summarizeByStatus(array $filters, ?string $lockedRegion): array
    {
        $summaryFilters = $filters;
        unset($summaryFilters['status']);

        $qb = $this->createQueryBuilder('o')
            ->select('o.status AS status', 'COUNT(o.id) AS total')
            ->groupBy('o.status');

        $this->applyFilters($qb, $summaryFilters, $lockedRegion);

        $rows = $qb->getQuery()->getArrayResult();
        $result = [];
        foreach ($rows as $row) {
            $result[(string) $row['status']] = (int) $row['total'];
        }

        return $result;
    }

    /**
     * @param array<string, mixed> $filters
     */
    protected function applyFilters(QueryBuilder $qb, array $filters, ?string $lockedRegion): void
    {
        $qb->andWhere('o.deletedAt IS NULL');

        if ($lockedRegion !== null && $lockedRegion !== '') {
            $qb->andWhere('o.region = :lockedRegion')
                ->setParameter('lockedRegion', $lockedRegion);
        } elseif (!empty($filters['region']) && is_string($filters['region'])) {
            $qb->andWhere('o.region = :region')
                ->setParameter('region', strtoupper(trim($filters['region'])));
        }

        if (!empty($filters['status']) && is_string($filters['status'])) {
            $status = strtoupper(trim($filters['status']));
            if (in_array($status, self::ALLOWED_STATUSES, true)) {
                $qb->andWhere('o.status = :status')
                    ->setParameter('status', $status);
            }
        }

        if (!empty($filters['date_from']) && is_string($filters['date_from'])) {
            $from = DateTimeImmutable::createFromFormat('!Y-m-d', trim($filters['date_from']));
            if ($from !== false) {
                $qb->andWhere('o.createdAt >= :dateFrom')
                    ->setParameter('dateFrom', $from->setTime(0, 0, 0));
            }
        }

        if (!empty($filters['date_to']) && is_string($filters['date_to'])) {
            $to = DateTimeImmutable::createFromFormat('!Y-m-d', trim($filters['date_to']));
            if ($to !== false) {
                $qb->andWhere('o.createdAt <= :dateTo')
                    ->setParameter('dateTo', $to->setTime(23, 59, 59));
            }
        }

        if (!empty($filters['keyword']) && is_string($filters['keyword'])) {
            $keyword = trim($filters['keyword']);
            if ($keyword !== '') {
                $escaped = addcslashes($keyword, '%_\\');
                $qb->andWhere('o.orderCode LIKE :keyword')
                    ->orWhere('o.customerPhone LIKE :keyword')
                    ->setParameter('keyword', '%' . $escaped . '%');
            }
        }
    }

    /**
     * @param array<string, mixed> $filters
     */
    private function applySorting(QueryBuilder $qb, array $filters): void
    {
        $requestedSort = isset($filters['sort_by']) && is_string($filters['sort_by'])
            ? strtolower(trim($filters['sort_by']))
            : 'created_at';
        $sortColumn = self::SORT_COLUMNS[$requestedSort] ?? self::SORT_COLUMNS['created_at'];

        $requestedDir = isset($filters['sort_dir']) && is_string($filters['sort_dir'])
            ? strtoupper(trim($filters['sort_dir']))
            : 'DESC';
        $sortDir = $requestedDir === 'ASC' ? 'ASC' : 'DESC';

        $qb->orderBy($sortColumn, $sortDir)
            ->addOrderBy('o.id', 'DESC');
    }

    /**
     * @return array<string, mixed>
     */
    private function serializeRow(Order $order): array
    {
        $warehouse = $order->getWarehouse();

        return [
            'id' => $order->getId(),
            'order_code' => $order->getOrderCode(),
            'customer_name' => $order->getCustomerName(),
            'customer_phone' => $order->getCustomerPhone(),
            'region' => $order->getRegion(),
            'warehouse_code' => $warehouse !== null ? $warehouse->getCode() : null,
            'status' => $order->getStatus(),
            'total_amount' => $order->getTotalAmount(),
            'created_at' => $order->getCreatedAt()->format('Y-m-d H:i:s'),
        ];
    }
}
