<?php

declare(strict_types=1);

namespace App\Security\Voter;

use App\Entity\StockTransfer;
use App\Security\StaffUser;
use Symfony\Component\Security\Core\Authentication\Token\TokenInterface;
use Symfony\Component\Security\Core\Authorization\Voter\Voter;

class WarehouseVoter extends Voter
{
    public const TRANSFER_VIEW = 'TRANSFER_VIEW';
    public const TRANSFER_CREATE = 'TRANSFER_CREATE';
    public const TRANSFER_EDIT = 'TRANSFER_EDIT';
    public const TRANSFER_DISPATCH = 'TRANSFER_DISPATCH';
    public const TRANSFER_RECEIVE = 'TRANSFER_RECEIVE';
    public const WAREHOUSE_REPORT = 'WAREHOUSE_REPORT';

    private const TRANSFER_ATTRIBUTES = [
        self::TRANSFER_VIEW,
        self::TRANSFER_EDIT,
        self::TRANSFER_DISPATCH,
        self::TRANSFER_RECEIVE,
    ];

    /**
     * @param string $attribute
     * @param mixed $subject
     */
    protected function supports($attribute, $subject): bool
    {
        if (in_array($attribute, self::TRANSFER_ATTRIBUTES, true)) {
            return $subject instanceof StockTransfer;
        }
        if ($attribute === self::TRANSFER_CREATE) {
            return is_array($subject) && isset($subject['id'], $subject['region']) && is_int($subject['id']) && is_string($subject['region']);
        }
        if ($attribute === self::WAREHOUSE_REPORT) {
            return is_array($subject) && array_key_exists('region', $subject) && array_key_exists('warehouse_ids', $subject);
        }
        return false;
    }

    /**
     * @param string $attribute
     * @param mixed $subject
     */
    protected function voteOnAttribute($attribute, $subject, TokenInterface $token): bool
    {
        $user = $token->getUser();
        if (!$user instanceof StaffUser || !$user->isActive()) {
            return false;
        }
        if ($user->isAdmin()) {
            return true;
        }
        if ($attribute === self::TRANSFER_CREATE) {
            return $this->canOperateWarehouse($user, (int) $subject['id'], (string) $subject['region']);
        }
        if ($attribute === self::WAREHOUSE_REPORT) {
            return $this->canAccessReportScope($user, $subject);
        }
        if (!$subject instanceof StockTransfer) {
            return false;
        }

        switch ($attribute) {
            case self::TRANSFER_VIEW:
                return $this->canViewTransfer($user, $subject);

            case self::TRANSFER_EDIT:
                return $this->canManageSourceWarehouse($user, $subject);

            case self::TRANSFER_DISPATCH:
                return $this->canManageSourceWarehouse($user, $subject);

            case self::TRANSFER_RECEIVE:
                return $this->canManageDestinationWarehouse($user, $subject);

            default:
                return false;
        }
    }

    private function canViewTransfer(StaffUser $user, StockTransfer $transfer): bool
    {
        return $this->canOperateWarehouse($user, $transfer->getSourceWarehouseId(), $transfer->getSourceRegion())
            || $this->canOperateWarehouse($user, $transfer->getDestinationWarehouseId(), $transfer->getDestinationRegion());
    }

    private function canManageSourceWarehouse(StaffUser $user, StockTransfer $transfer): bool
    {
        return $this->canOperateWarehouse(
            $user,
            $transfer->getSourceWarehouseId(),
            $transfer->getSourceRegion()
        );
    }

    private function canManageDestinationWarehouse(StaffUser $user, StockTransfer $transfer): bool
    {
        return $this->canOperateWarehouse(
            $user,
            $transfer->getDestinationWarehouseId(),
            $transfer->getDestinationRegion()
        );
    }

    private function canOperateWarehouse(StaffUser $user, int $warehouseId, string $warehouseRegion): bool
    {
        if ($user->isRegionalDirector()) {
            return $user->belongsToRegion($warehouseRegion);
        }
        if (!$user->isAssignedToWarehouse($warehouseId) || !$user->belongsToRegion($warehouseRegion)) {
            return false;
        }
        return $user->hasRole(StaffUser::ROLE_WAREHOUSE_STAFF) || $user->isWarehouseManager();
    }

    /** @param array<string, mixed> $scope */
    private function canAccessReportScope(StaffUser $user, array $scope): bool
    {
        $requestedRegion = isset($scope['region']) && $scope['region'] !== null ? (string) $scope['region'] : null;
        $requestedWarehouses = isset($scope['warehouse_ids']) && is_array($scope['warehouse_ids'])
            ? array_map('intval', $scope['warehouse_ids'])
            : [];

        if ($requestedRegion !== null && !$user->belongsToRegion($requestedRegion)) {
            return false;
        }
        if ($user->isRegionalDirector()) {
            return true;
        }
        if (!$user->isWarehouseManager() && !$user->hasRole(StaffUser::ROLE_WAREHOUSE_STAFF)) {
            return false;
        }
        if ($requestedWarehouses === []) {
            return count($user->getAssignedWarehouseIds()) > 0;
        }
        foreach ($requestedWarehouses as $wid) {
            if (!$user->isAssignedToWarehouse($wid)) {
                return false;
            }
        }
        return true;
    }
}
