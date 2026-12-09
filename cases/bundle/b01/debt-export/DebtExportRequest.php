<?php

declare(strict_types=1);

namespace App\Request;

use App\Entity\StaffUser;
use DateTimeImmutable;

class DebtExportRequest
{
    public const ALLOWED_STATUSES = ['pending', 'overdue', 'paid'];

    public const ALLOWED_SORT_FIELDS = ['due_date', 'balance', 'dealer_code'];

    private const MAX_RANGE_DAYS = 366;

    /** @var array<string, mixed> */
    private array $query;

    private StaffUser $currentUser;

    /** @var array<string, string> */
    private array $errors = [];

    /**
     * @param array<string, mixed> $query
     */
    public function __construct(array $query, StaffUser $currentUser)
    {
        $this->query = $query;
        $this->currentUser = $currentUser;
    }

    /**
     * @return array<string, string>
     */
    public function rules(): array
    {
        return [
            'date_from' => 'required|date_format:Y-m-d',
            'date_to' => 'required|date_format:Y-m-d',
            'statuses' => 'required|array|min:1',
            'statuses.*' => 'required|string|in:pending,overdue,paid',
            'sort_by' => 'nullable|string|in:due_date,balance,dealer_code',
            'sort_dir' => 'nullable|string|in:asc,desc',
        ];
    }

    public function authorize(): bool
    {
        return in_array('ROLE_ACCOUNTANT', $this->currentUser->getRoles(), true)
            || in_array('ROLE_FINANCE_MANAGER', $this->currentUser->getRoles(), true);
    }

    public function validate(): bool
    {
        $this->errors = [];

        $from = $this->parseDate($this->query['date_from'] ?? null);
        $to = $this->parseDate($this->query['date_to'] ?? null);

        if ($from === null) {
            $this->errors['date_from'] = 'Ngày bắt đầu kỳ đối soát không đúng định dạng YYYY-MM-DD.';
        }
        if ($to === null) {
            $this->errors['date_to'] = 'Ngày kết thúc kỳ đối soát không đúng định dạng YYYY-MM-DD.';
        }
        if ($from !== null && $to !== null) {
            if ($from > $to) {
                $this->errors['date_to'] = 'Ngày kết thúc phải lớn hơn hoặc bằng ngày bắt đầu.';
            } elseif ((int) $from->diff($to)->days > self::MAX_RANGE_DAYS) {
                $this->errors['date_to'] = 'Khoảng thời gian xuất đối soát tối đa 366 ngày.';
            }
        }

        $statuses = $this->query['statuses'] ?? null;
        if (!is_array($statuses) || empty($statuses)) {
            $this->errors['statuses'] = 'Vui lòng chọn ít nhất một trạng thái công nợ.';
        } else {
            foreach ($statuses as $item) {
                if (!is_string($item) || !in_array(strtolower(trim($item)), self::ALLOWED_STATUSES, true)) {
                    $this->errors['statuses'] = 'Trạng thái công nợ chỉ chấp nhận pending, overdue hoặc paid.';
                    break;
                }
            }
        }

        if (isset($this->query['sort_by']) && $this->query['sort_by'] !== '') {
            $sortBy = is_string($this->query['sort_by']) ? strtolower(trim($this->query['sort_by'])) : '';
            if (!in_array($sortBy, self::ALLOWED_SORT_FIELDS, true)) {
                $this->errors['sort_by'] = 'Trường sắp xếp không hợp lệ.';
            }
        }

        if (isset($this->query['sort_dir']) && $this->query['sort_dir'] !== '') {
            $dir = is_string($this->query['sort_dir']) ? strtolower(trim($this->query['sort_dir'])) : '';
            if (!in_array($dir, ['asc', 'desc'], true)) {
                $this->errors['sort_dir'] = 'Chiều sắp xếp chỉ chấp nhận asc hoặc desc.';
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

    /**
     * @return array<int, string>
     */
    public function getStatuses(): array
    {
        $raw = is_array($this->query['statuses'] ?? null) ? $this->query['statuses'] : [];
        $normalized = [];
        foreach ($raw as $item) {
            if (is_string($item)) {
                $val = strtolower(trim($item));
                if (in_array($val, self::ALLOWED_STATUSES, true)) {
                    $normalized[] = $val;
                }
            }
        }

        return array_values(array_unique($normalized));
    }

    public function getSortBy(): string
    {
        $val = isset($this->query['sort_by']) && is_string($this->query['sort_by'])
            ? strtolower(trim($this->query['sort_by']))
            : 'due_date';

        return in_array($val, self::ALLOWED_SORT_FIELDS, true) ? $val : 'due_date';
    }

    public function getSortDir(): string
    {
        $val = isset($this->query['sort_dir']) && is_string($this->query['sort_dir'])
            ? strtoupper(trim($this->query['sort_dir']))
            : 'ASC';

        return $val === 'DESC' ? 'DESC' : 'ASC';
    }

    public function getLockedRegion(): ?string
    {
        return $this->currentUser->getLockedRegion();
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
