<?php

declare(strict_types=1);

namespace App\Repository;

use App\Entity\Order;
use App\Request\RevenueSummaryRequest;
use Doctrine\Bundle\DoctrineBundle\Repository\ServiceEntityRepository;
use Doctrine\Persistence\ManagerRegistry;

class RevenueSummaryRepository extends ServiceEntityRepository
{
    private const SORT_EXPRESSIONS = [
        'revenue' => 'totalRevenue',
        'orders' => 'orderCount',
    ];

    public function __construct(ManagerRegistry $registry)
    {
        parent::__construct($registry, Order::class);
    }

    /**
     * @return array<string, mixed>
     */
    public function fetchTwoPhaseSummary(RevenueSummaryRequest $request, ?string $lockedRegion): array
    {
        $dateFrom = $request->getDateFrom() . ' 00:00:00';
        $dateTo = $request->getDateTo() . ' 23:59:59';
        $effectiveRegion = ($lockedRegion !== null && $lockedRegion !== '')
            ? $lockedRegion
            : $request->getRegion();

        $topGroups = $this->runPhaseOneAggregate(
            $request->getGroupBy(),
            $dateFrom,
            $dateTo,
            $effectiveRegion,
            $request->getStatus(),
            $request->getSortMetric(),
            $request->getLimit()
        );

        if (empty($topGroups)) {
            return [
                'groups' => [],
                'totals' => [
                    'order_count' => 0,
                    'gross_revenue' => 0.0,
                    'refund_amount' => 0.0,
                    'net_revenue' => 0.0,
                ],
            ];
        }

        $groupKeys = array_values(array_unique(array_map(
            static function (array $row): string {
                return (string) $row['groupKey'];
            },
            $topGroups
        )));

        $refundMap = $this->runPhaseTwoRefundBreakdown($groupKeys, $dateFrom, $dateTo, $effectiveRegion);

        $rows = [];
        $totalOrders = 0;
        $totalGross = 0.0;
        $totalRefund = 0.0;

        foreach ($topGroups as $group) {
            $key = (string) $group['groupKey'];
            $orders = (int) $group['orderCount'];
            $gross = (float) $group['totalRevenue'];
            $refund = $refundMap[$key] ?? 0.0;

            $totalOrders += $orders;
            $totalGross += $gross;
            $totalRefund += $refund;

            $rows[] = [
                'group_key' => $key,
                'order_count' => $orders,
                'gross_revenue' => round($gross, 2),
                'refund_amount' => round($refund, 2),
                'net_revenue' => round($gross - $refund, 2),
            ];
        }

        return [
            'groups' => $rows,
            'totals' => [
                'order_count' => $totalOrders,
                'gross_revenue' => round($totalGross, 2),
                'refund_amount' => round($totalRefund, 2),
                'net_revenue' => round($totalGross - $totalRefund, 2),
            ],
        ];
    }

    /**
     * @return array<int, array<string, mixed>>
     */
    private function runPhaseOneAggregate(
        string $groupField,
        string $dateFrom,
        string $dateTo,
        ?string $region,
        ?string $status,
        string $sortMetric,
        int $limit
    ): array {
        $orderExpr = self::SORT_EXPRESSIONS[$sortMetric] ?? self::SORT_EXPRESSIONS['revenue'];

        $dql = "SELECT o.{$groupField} AS groupKey, COUNT(o.id) AS orderCount, SUM(o.netAmount) AS totalRevenue "
            . 'FROM App\Entity\Order o '
            . 'WHERE o.deletedAt IS NULL AND o.createdAt >= :dateFrom AND o.createdAt <= :dateTo ';

        $params = [
            'dateFrom' => $dateFrom,
            'dateTo' => $dateTo,
        ];

        if ($region !== null) {
            $dql .= 'AND o.region = :region ';
            $params['region'] = $region;
        }

        if ($status !== null) {
            $dql .= 'AND o.status = :status ';
            $params['status'] = $status;
        }

        $dql .= "GROUP BY o.{$groupField} ORDER BY {$orderExpr} DESC";

        $query = $this->getEntityManager()
            ->createQuery($dql)
            ->setParameters($params)
            ->setMaxResults($limit);

        return $query->getArrayResult();
    }

    /**
     * @param array<int, string> $groupKeys
     * @return array<string, float>
     */
    private function runPhaseTwoRefundBreakdown(
        array $groupKeys,
        string $dateFrom,
        string $dateTo,
        ?string $region
    ): array {
        $qb = $this->getEntityManager()->createQueryBuilder();
        $qb->select('r.groupReference AS groupKey', 'SUM(r.refundAmount) AS totalRefund')
            ->from('App\Entity\OrderRefund', 'r')
            ->where('r.createdAt >= :dateFrom')
            ->andWhere('r.createdAt <= :dateTo')
            ->andWhere('r.groupReference IN (:groupKeys)')
            ->setParameter('dateFrom', $dateFrom)
            ->setParameter('dateTo', $dateTo)
            ->setParameter('groupKeys', $groupKeys)
            ->groupBy('r.groupReference');

        if ($region !== null) {
            $qb->andWhere('r.region = :region')
                ->setParameter('region', $region);
        }

        $result = [];
        foreach ($qb->getQuery()->getArrayResult() as $row) {
            $result[(string) $row['groupKey']] = (float) $row['totalRefund'];
        }

        return $result;
    }
}
