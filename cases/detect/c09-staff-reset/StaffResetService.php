<?php

declare(strict_types=1);

namespace App\Service;

use DateInterval;
use DateTimeImmutable;
use Doctrine\DBAL\Connection;
use Psr\Log\LoggerInterface;
use Symfony\Component\Mailer\MailerInterface;
use Symfony\Component\Mime\Email;
use Throwable;

class StaffResetService
{
    private const TOKEN_TTL_MINUTES = 15;
    private const REQUEST_COOLDOWN_SECONDS = 60;
    private const MIN_PASSWORD_LENGTH = 12;
    private const MAX_PASSWORD_LENGTH = 128;

    private Connection $connection;
    private MailerInterface $mailer;
    private LoggerInterface $logger;
    private string $appBaseUrl;
    private string $senderAddress;

    public function __construct(
        Connection $connection,
        MailerInterface $mailer,
        LoggerInterface $logger,
        string $appBaseUrl,
        string $senderAddress
    ) {
        $this->connection = $connection;
        $this->mailer = $mailer;
        $this->logger = $logger;
        $this->appBaseUrl = rtrim($appBaseUrl, '/');
        $this->senderAddress = $senderAddress;
    }

    /**
     * @return array<string, mixed>
     */
    public function requestReset(string $email, string $clientIp): array
    {
        $normalizedEmail = strtolower(trim($email));
        $genericResponse = [
            'status' => 'success',
            'message' => 'Nếu email tồn tại trong hệ thống, liên kết đặt lại mật khẩu đã được gửi.',
            'data' => ['expires_in_minutes' => self::TOKEN_TTL_MINUTES],
        ];

        if ($normalizedEmail === '' || filter_var($normalizedEmail, FILTER_VALIDATE_EMAIL) === false) {
            return ['status' => 'invalid', 'message' => 'Địa chỉ email không hợp lệ.', 'data' => null];
        }

        $staff = $this->connection->fetchAssociative(
            'SELECT id, email, full_name, is_active FROM staff_users WHERE email = :email LIMIT 1',
            ['email' => $normalizedEmail]
        );
        if ($staff === false || !(bool) $staff['is_active']) {
            return $genericResponse;
        }

        $staffId = (int) $staff['id'];
        $now = new DateTimeImmutable();
        $cooldownThreshold = $now->sub(new DateInterval('PT' . self::REQUEST_COOLDOWN_SECONDS . 'S'));

        $recent = $this->connection->fetchOne(
            'SELECT id FROM staff_reset_tokens WHERE staff_id = :staffId AND created_at >= :threshold LIMIT 1',
            ['staffId' => $staffId, 'threshold' => $cooldownThreshold->format('Y-m-d H:i:s')]
        );
        if ($recent !== false) {
            return $genericResponse;
        }

        $rawToken = bin2hex(random_bytes(32));
        $tokenHash = hash('sha256', $rawToken);
        $expiresAt = $now->add(new DateInterval('PT' . self::TOKEN_TTL_MINUTES . 'M'));

        $this->connection->beginTransaction();
        try {
            $this->connection->executeStatement(
                'UPDATE staff_reset_tokens SET used_at = :now WHERE staff_id = :staffId AND used_at IS NULL',
                ['now' => $now->format('Y-m-d H:i:s'), 'staffId' => $staffId]
            );
            $this->connection->insert('staff_reset_tokens', [
                'staff_id' => $staffId,
                'token_hash' => $tokenHash,
                'requested_ip' => substr($clientIp, 0, 45),
                'expires_at' => $expiresAt->format('Y-m-d H:i:s'),
                'used_at' => null,
                'created_at' => $now->format('Y-m-d H:i:s'),
            ]);
            $this->connection->commit();
        } catch (Throwable $e) {
            if ($this->connection->isTransactionActive()) {
                $this->connection->rollBack();
            }
            $this->logger->error('Failed to issue staff reset token', ['staff_id' => $staffId, 'error' => $e->getMessage()]);

            return ['status' => 'error', 'message' => 'Không thể xử lý yêu cầu đặt lại mật khẩu lúc này.', 'data' => null];
        }

        $resetUrl = $this->appBaseUrl . '/staff/reset-password?token=' . rawurlencode($rawToken);
        $this->sendResetEmail((string) $staff['email'], (string) $staff['full_name'], $resetUrl);

        return $genericResponse;
    }

    /**
     * @return array<string, mixed>
     */
    public function verifyResetToken(string $rawToken): array
    {
        if ($this->findActiveTokenRecord($rawToken) === null) {
            return ['status' => 'invalid', 'message' => 'Liên kết đặt lại mật khẩu không hợp lệ hoặc đã hết hạn.', 'data' => ['valid' => false]];
        }

        return ['status' => 'success', 'message' => 'Mã đặt lại mật khẩu hợp lệ.', 'data' => ['valid' => true]];
    }

    /**
     * @return array<string, mixed>
     */
    public function confirmReset(string $rawToken, string $newPassword): array
    {
        $policyError = $this->validatePasswordPolicy($newPassword);
        if ($policyError !== null) {
            return ['status' => 'invalid', 'message' => $policyError, 'data' => null];
        }

        $record = $this->findActiveTokenRecord($rawToken);
        if ($record === null) {
            return ['status' => 'invalid', 'message' => 'Liên kết đặt lại mật khẩu không hợp lệ hoặc đã được sử dụng.', 'data' => null];
        }

        $tokenHash = hash('sha256', trim($rawToken));
        $nowStr = (new DateTimeImmutable())->format('Y-m-d H:i:s');
        $passwordHash = password_hash($newPassword, PASSWORD_ARGON2ID);
        $staffId = (int) $record['staff_id'];

        $this->connection->beginTransaction();
        try {
            $tokenStmt = $this->connection->prepare(
                'UPDATE staff_reset_tokens SET used_at = :now
                 WHERE id = :id AND token_hash = :tokenHash AND used_at IS NULL AND expires_at > :now'
            );
            $tokenStmt->execute(['now' => $nowStr, 'id' => (int) $record['id'], 'tokenHash' => $tokenHash]);
            if ($tokenStmt->rowCount() !== 1) {
                $this->connection->rollBack();

                return ['status' => 'invalid', 'message' => 'Liên kết đặt lại mật khẩu đã hết hạn hoặc đã được sử dụng.', 'data' => null];
            }

            $userStmt = $this->connection->prepare(
                'UPDATE staff_users SET password_hash = :passwordHash, password_changed_at = :now, updated_at = :now
                 WHERE id = :staffId AND is_active = 1'
            );
            $userStmt->execute(['passwordHash' => $passwordHash, 'now' => $nowStr, 'staffId' => $staffId]);
            if ($userStmt->rowCount() !== 1) {
                $this->connection->rollBack();

                return ['status' => 'forbidden', 'message' => 'Tài khoản nhân viên đã bị khóa.', 'data' => null];
            }

            $this->connection->executeStatement('DELETE FROM staff_sessions WHERE staff_id = :staffId', ['staffId' => $staffId]);
            $this->connection->commit();

            $this->logger->info('Staff password reset completed', ['staff_id' => $staffId]);

            return ['status' => 'success', 'message' => 'Đặt lại mật khẩu thành công. Vui lòng đăng nhập lại.', 'data' => ['password_changed_at' => $nowStr]];
        } catch (Throwable $e) {
            if ($this->connection->isTransactionActive()) {
                $this->connection->rollBack();
            }
            $this->logger->error('Staff password reset failed', ['staff_id' => $staffId, 'error' => $e->getMessage()]);

            return ['status' => 'error', 'message' => 'Không thể cập nhật mật khẩu lúc này.', 'data' => null];
        }
    }

    /**
     * @return array<string, mixed>|null
     */
    private function findActiveTokenRecord(string $rawToken): ?array
    {
        $trimmed = trim($rawToken);
        if (!preg_match('/^[a-f0-9]{64}$/', $trimmed)) {
            return null;
        }

        $tokenHash = hash('sha256', $trimmed);
        $record = $this->connection->fetchAssociative(
            'SELECT id, staff_id, token_hash, expires_at, used_at FROM staff_reset_tokens WHERE token_hash = :tokenHash LIMIT 1',
            ['tokenHash' => $tokenHash]
        );
        if ($record === false || $record['used_at'] !== null) {
            return null;
        }
        if (!hash_equals((string) $record['token_hash'], $tokenHash)) {
            return null;
        }

        return (string) $record['expires_at'] > (new DateTimeImmutable())->format('Y-m-d H:i:s') ? $record : null;
    }

    private function validatePasswordPolicy(string $password): ?string
    {
        $length = strlen($password);
        if ($length < self::MIN_PASSWORD_LENGTH || $length > self::MAX_PASSWORD_LENGTH) {
            return 'Mật khẩu mới phải có từ 12 đến 128 ký tự.';
        }
        if (!preg_match('/[A-Z]/', $password) || !preg_match('/[a-z]/', $password) || !preg_match('/[0-9]/', $password)) {
            return 'Mật khẩu mới phải bao gồm chữ hoa, chữ thường và chữ số.';
        }

        return null;
    }

    private function sendResetEmail(string $recipientEmail, string $fullName, string $resetUrl): void
    {
        $safeName = str_replace(["\r", "\n"], '', $fullName);
        $message = (new Email())
            ->from($this->senderAddress)
            ->to($recipientEmail)
            ->subject('Đặt lại mật khẩu tài khoản kho')
            ->text("Xin chào {$safeName},\n\nMở liên kết sau trong vòng 15 phút để đặt lại mật khẩu:\n{$resetUrl}\n");

        $this->mailer->send($message);
    }
}
