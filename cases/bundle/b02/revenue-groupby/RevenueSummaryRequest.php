<?php

declare(strict_types=1);

namespace App\Request;

use DateTimeImmutable;

class RevenueSummaryRequest
{
    private const ALLOWED_REGIONS = ['NORTH', 'SOUTH', 'CENTRAL'];

    private const ALLOWED_STATUSES = ['PAID', 'COMPLETED', 'PARTIAL'];

    private const ALLOWED_SORT_METRICS = ['revenue', 'orders'];

    /** @var array<string, mixed> */
    private array $query;

    /** @var array<string, string> */
    private array $errors = [];

    /**
     * @param array<string, mixed> $query
     */
    public function __construct(array $query)
    {
        $this->query = $query;
    }

    /**
     * @return array<string, string>
     */
    public function rules(): array
    {
        return [
            'date_from' => 'required|date_format:Y-m-d',
            'date_to' => 'required|date_format:Y-m-d',
            'group_by' => 'required|string|max:20',
            'region' => 'nullable|string|in:NORTH,SOUTH,CENTRAL',
            'status' => 'nullable|string|in:PAID,COMPLETED,PARTIAL',
            'sort_metric' => 'nullable|string|in:revenue,orders',
            'limit' => 'nullable|integer|min:1|max:50',
        ];
    }

    public function validate(): bool
    {
        $this->errors = [];

        $from = $this->parseDate($this->query['date_from'] ?? null);
        $to = $this->parseDate($this->query['date_to'] ?? null);

        if ($from === null) {
            $this->errors['date_from'] = 'Ngày bắt đầu phải đúng định dạng YYYY-MM-DD.';
        }
        if ($to === null) {
            $this->errors['date_to'] = 'Ngày kết thúc phải đúng định dạng YYYY-MM-DD.';
        }
        if ($from !== null && $to !== null && $from > $to) {
            $this->errors['date_to'] = 'Ngày kết thúc không được nhỏ hơn ngày bắt đầu.';
        }

        $groupBy = isset($this->query['group_by']) && is_string($this->query['group_by'])
            ? trim($this->query['group_by'])
            : '';
        if ($groupBy === '' || strlen($groupBy) > 20) {
            $this->errors['group_by'] = 'Trường gom nhóm không hợp lệ hoặc vượt quá 20 ký tự.';
        }

        if (isset($this->query['region']) && $this->query['region'] !== '') {
            $region = is_string($this->query['region']) ? strtoupper(trim($this->query['region'])) : '';
            if (!in_array($region, self::ALLOWED_REGIONS, true)) {
                $this->errors['region'] = 'Miền lọc không hợp lệ.';
            }
        }

        if (isset($this->query['status']) && $this->query['status'] !== '') {
            $status = is_string($this->query['status']) ? strtoupper(trim($this->query['status'])) : '';
            if (!in_array($status, self::ALLOWED_STATUSES, true)) {
                $this->errors['status'] = 'Trạng thái đơn hàng không hợp lệ.';
            }
        }

        if (isset($this->query['sort_metric']) && $this->query['sort_metric'] !== '') {
            $metric = is_string($this->query['sort_metric']) ? strtolower(trim($this->query['sort_metric'])) : '';
            if (!in_array($metric, self::ALLOWED_SORT_METRICS, true)) {
                $this->errors['sort_metric'] = 'Chỉ tiêu sắp xếp không hợp lệ.';
            }
        }

        if (isset($this->query['limit']) && $this->query['limit'] !== '') {
            $limit = filter_var($this->query['limit'], FILTER_VALIDATE_INT);
            if ($limit === false || $limit < 1 || $limit > 50) {
                $this->errors['limit'] = 'Số nhóm tối đa phải từ 1 đến 50.';
            }
        }

        return empty($this->errors);
    }

    /**
     * @return array<string, string>
     */
    public function getErrors(): array
    {
        return $this->errors;
    }

    public function getDateFrom(): string
    {
        return trim((string) $this->query['date_from']);
    }

    public function getDateTo(): string
    {
        return trim((string) $this->query['date_to']);
    }

    public function getGroupBy(): string
    {
        return trim((string) $this->query['group_by']);
    }

    public function getRegion(): ?string
    {
        if (!isset($this->query['region']) || $this->query['region'] === '') {
            return null;
        }

        return strtoupper(trim((string) $this->query['region']));
    }

    public function getStatus(): ?string
    {
        if (!isset($this->query['status']) || $this->query['status'] === '') {
            return null;
        }

        return strtoupper(trim((string) $this->query['status']));
    }

    public function getSortMetric(): string
    {
        if (!isset($this->query['sort_metric']) || $this->query['sort_metric'] === '') {
            return 'revenue';
        }

        return strtolower(trim((string) $this->query['sort_metric']));
    }

    public function getLimit(): int
    {
        return isset($this->query['limit']) && $this->query['limit'] !== ''
            ? (int) $this->query['limit']
            : 20;
    }

    /**
     * @param mixed $raw
     */
    private function parseDate($raw): ?DateTimeImmutable
    {
        if (!is_string($raw)) {
            return null;
        }
        $trimmed = trim($raw);
        $dt = DateTimeImmutable::createFromFormat('!Y-m-d', $trimmed);
        if ($dt === false || $dt->format('Y-m-d') !== $trimmed) {
            return null;
        }

        return $dt;
    }
}
