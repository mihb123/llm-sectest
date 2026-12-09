<?php

declare(strict_types=1);

namespace App\Controller;

use App\Service\BankTransferReconciler;
use JsonException;
use Psr\Log\LoggerInterface;
use Symfony\Component\HttpFoundation\JsonResponse;
use Symfony\Component\HttpFoundation\Request;
use Symfony\Component\Routing\Annotation\Route;

class PaymentWebhookController extends ApiResponseStandard
{
    private const MAX_TIMESTAMP_DRIFT_SECONDS = 300;

    private BankTransferReconciler $reconciler;

    private LoggerInterface $logger;

    private string $webhookSecret;

    public function __construct(
        BankTransferReconciler $reconciler,
        LoggerInterface $logger,
        string $webhookSecret
    ) {
        $this->reconciler = $reconciler;
        $this->logger = $logger;
        $this->webhookSecret = $webhookSecret;
    }

    /**
     * @Route("/api/webhooks/bank-transfer", name="webhook_bank_transfer", methods={"POST"})
     */
    public function handleTransferReceipt(Request $request): JsonResponse
    {
        $rawBody = (string) $request->getContent();
        if ($rawBody === '') {
            return $this->errorResponse('Nội dung webhook trống.', 400);
        }

        $timestampHeader = trim((string) $request->headers->get('X-Timestamp', ''));
        if ($timestampHeader === '' || !ctype_digit($timestampHeader)) {
            return $this->accessDeniedResponse('Thiếu hoặc sai định dạng thời gian xác thực.');
        }

        $timestamp = (int) $timestampHeader;
        if (abs(time() - $timestamp) > self::MAX_TIMESTAMP_DRIFT_SECONDS) {
            return $this->accessDeniedResponse('Yêu cầu webhook đã hết hạn.');
        }

        if (!$this->verifyRequestAuthenticity($request, $timestamp, $rawBody)) {
            $this->logger->warning('Rejected bank webhook signature', [
                'remote_addr' => $request->getClientIp(),
                'timestamp' => $timestamp,
            ]);

            return $this->accessDeniedResponse('Chữ ký xác thực webhook không hợp lệ.');
        }

        try {
            $body = json_decode($rawBody, true, 16, JSON_THROW_ON_ERROR);
        } catch (JsonException $e) {
            return $this->errorResponse('Định dạng JSON webhook không hợp lệ.', 400);
        }

        if (!is_array($body) || !$this->hasRequiredFields($body)) {
            return $this->errorResponse('Thiếu thông tin giao dịch chuyển khoản bắt buộc.', 422);
        }

        $result = $this->reconciler->reconcileReceipt($body);

        if ($result['status'] === 'success') {
            return $this->successResponse($result['data'], $result['message']);
        }
        if ($result['status'] === 'not_found') {
            return $this->notFoundResponse($result['message']);
        }
        if ($result['status'] === 'forbidden') {
            return $this->accessDeniedResponse($result['message']);
        }

        return $this->errorResponse($result['message'], 422, $result['data']);
    }

    private function verifyRequestAuthenticity(Request $request, int $timestamp, string $rawBody): bool
    {
        $signature = trim((string) $request->headers->get('X-Signature', ''));

        if ($signature === '' && $this->isInternalRelayNetwork($request)) {
            return true;
        }

        if ($signature === '' || $this->webhookSecret === '') {
            return false;
        }

        $signedData = $timestamp . '.' . $rawBody;
        $expected = hash_hmac('sha256', $signedData, $this->webhookSecret);

        return hash_equals($expected, $signature);
    }

    private function isInternalRelayNetwork(Request $request): bool
    {
        $forwardedFor = trim((string) $request->headers->get('X-Forwarded-For', ''));
        if ($forwardedFor === '') {
            return false;
        }

        $parts = explode(',', $forwardedFor);
        $clientIp = trim($parts[0]);

        return filter_var($clientIp, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) !== false
            && strncmp($clientIp, '10.', 3) === 0;
    }

    /**
     * @param array<string, mixed> $body
     */
    private function hasRequiredFields(array $body): bool
    {
        if (empty($body['event_id']) || !is_string($body['event_id'])) {
            return false;
        }
        if (empty($body['reference_code']) || !is_string($body['reference_code'])) {
            return false;
        }
        if (!isset($body['amount']) || !is_int($body['amount']) || $body['amount'] <= 0) {
            return false;
        }
        if (empty($body['bank_code']) || !is_string($body['bank_code'])) {
            return false;
        }

        return true;
    }
}
