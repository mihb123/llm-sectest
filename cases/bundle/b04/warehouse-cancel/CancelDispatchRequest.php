<?php

declare(strict_types=1);

namespace App\Request;

use App\Entity\StaffUser;
use App\Repository\OrderRepository;

class CancelDispatchRequest
{
    private const ALLOWED_REASON_CODES = [
        'CUSTOMER_CANCELLED',
        'OUT_OF_STOCK',
        'DUPLICATE_ORDER',
        'ADDRESS_INVALID',
    ];

    /** @var array<string, mixed> */
    private array $input;

    private StaffUser $currentUser;

    private OrderRepository $orderRepository;

    /** @var array<string, string> */
    private array $errors = [];

    /**
     * @param array<string, mixed> $input
     */
    public function __construct(
        array $input,
        StaffUser $currentUser,
        OrderRepository $orderRepository
    ) {
        $this->input = $input;
        $this->currentUser = $currentUser;
        $this->orderRepository = $orderRepository;
    }

    /**
     * @return array<string, string>
     */
    public function rules(): array
    {
        return [
            'order_id' => 'required|integer|min:1|exists:orders,id',
            'reason_code' => 'required|string|in:CUSTOMER_CANCELLED,OUT_OF_STOCK,DUPLICATE_ORDER,ADDRESS_INVALID',
            'note' => 'nullable|string|max:255',
        ];
    }

    public function authorize(): bool
    {
        return in_array('ROLE_WAREHOUSE', $this->currentUser->getRoles(), true)
            || in_array('ROLE_WAREHOUSE_MANAGER', $this->currentUser->getRoles(), true);
    }

    public function validate(): bool
    {
        $this->errors = [];

        $orderId = filter_var($this->input['order_id'] ?? null, FILTER_VALIDATE_INT);
        if ($orderId === false || $orderId < 1) {
            $this->errors['order_id'] = 'Mã đơn hàng không hợp lệ.';
        } elseif ($this->orderRepository->find($orderId) === null) {
            $this->errors['order_id'] = 'Không tìm thấy đơn hàng trong hệ thống.';
        }

        $reasonCode = isset($this->input['reason_code']) && is_string($this->input['reason_code'])
            ? strtoupper(trim($this->input['reason_code']))
            : '';
        if (!in_array($reasonCode, self::ALLOWED_REASON_CODES, true)) {
            $this->errors['reason_code'] = 'Lý do hủy phiếu xuất không hợp lệ.';
        }

        if (isset($this->input['note'])) {
            if (!is_string($this->input['note']) || mb_strlen(trim($this->input['note'])) > 255) {
                $this->errors['note'] = 'Ghi chú tối đa 255 ký tự.';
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

    public function getOrderId(): int
    {
        return (int) $this->input['order_id'];
    }

    public function getReasonCode(): string
    {
        return strtoupper(trim((string) $this->input['reason_code']));
    }

    public function getNote(): string
    {
        return isset($this->input['note']) ? trim((string) $this->input['note']) : '';
    }

    public function getActor(): StaffUser
    {
        return $this->currentUser;
    }
}
