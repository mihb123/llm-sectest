<?php

declare(strict_types=1);

namespace App\Security;

use App\Entity\StockTransfer;
use InvalidArgumentException;
use Symfony\Component\Security\Core\User\UserInterface;

class StaffUser implements UserInterface
{
    public const ROLE_WAREHOUSE_STAFF = 'ROLE_WAREHOUSE_STAFF';
    public const ROLE_WAREHOUSE_MANAGER = 'ROLE_WAREHOUSE_MANAGER';
    public const ROLE_REGIONAL_DIRECTOR = 'ROLE_REGIONAL_DIRECTOR';
    public const ROLE_ADMIN = 'ROLE_ADMIN';

    private int $id;
    private string $employeeCode;
    private string $email;
    private string $fullName;
    private string $region;
    private bool $active;

    /** @var string[] */
    private array $roles;

    /** @var int[] */
    private array $assignedWarehouseIds;

    /**
     * @param string[] $roles
     * @param int[] $assignedWarehouseIds
     */
    public function __construct(
        int $id,
        string $employeeCode,
        string $email,
        string $fullName,
        string $region,
        array $roles,
        array $assignedWarehouseIds,
        bool $active = true
    ) {
        if (!in_array($region, StockTransfer::VALID_REGIONS, true)) {
            throw new InvalidArgumentException(sprintf('Unknown staff region: %s', $region));
        }

        $this->id = $id;
        $this->employeeCode = $employeeCode;
        $this->email = $email;
        $this->fullName = $fullName;
        $this->region = $region;
        $this->active = $active;
        $this->roles = array_values(array_unique(array_map('strval', $roles)));

        $cleanIds = [];
        foreach ($assignedWarehouseIds as $wid) {
            $idInt = (int) $wid;
            if ($idInt > 0) {
                $cleanIds[$idInt] = $idInt;
            }
        }
        $this->assignedWarehouseIds = array_values($cleanIds);
    }

    public function getId(): int { return $this->id; }
    public function getEmployeeCode(): string { return $this->employeeCode; }
    public function getEmail(): string { return $this->email; }
    public function getFullName(): string { return $this->fullName; }
    public function getRegion(): string { return $this->region; }
    public function isActive(): bool { return $this->active; }

    /** @return string[] */
    public function getRoles(): array
    {
        $roles = $this->roles;
        if (!in_array('ROLE_USER', $roles, true)) {
            $roles[] = 'ROLE_USER';
        }
        return $roles;
    }

    public function hasRole(string $role): bool { return in_array($role, $this->roles, true); }
    public function isAdmin(): bool { return $this->hasRole(self::ROLE_ADMIN); }
    public function isRegionalDirector(): bool { return $this->hasRole(self::ROLE_REGIONAL_DIRECTOR); }
    public function isWarehouseManager(): bool { return $this->hasRole(self::ROLE_WAREHOUSE_MANAGER); }

    public function isWarehouseStaff(): bool
    {
        return $this->hasRole(self::ROLE_WAREHOUSE_STAFF)
            || $this->hasRole(self::ROLE_WAREHOUSE_MANAGER)
            || $this->hasRole(self::ROLE_REGIONAL_DIRECTOR)
            || $this->hasRole(self::ROLE_ADMIN);
    }

    /** @return int[] */
    public function getAssignedWarehouseIds(): array { return $this->assignedWarehouseIds; }
    public function isAssignedToWarehouse(int $warehouseId): bool { return in_array($warehouseId, $this->assignedWarehouseIds, true); }
    public function belongsToRegion(string $region): bool { return $this->region === $region; }

    public function getPassword(): ?string { return null; }
    public function getSalt(): ?string { return null; }
    public function getUsername(): string { return $this->email; }
    public function eraseCredentials(): void {}
}
