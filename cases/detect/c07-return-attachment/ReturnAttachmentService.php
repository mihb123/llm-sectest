<?php

declare(strict_types=1);

namespace App\Service;

use DateTimeImmutable;
use Doctrine\DBAL\Connection;
use finfo;
use Psr\Log\LoggerInterface;
use Symfony\Component\HttpFoundation\BinaryFileResponse;
use Symfony\Component\HttpFoundation\File\UploadedFile;
use Symfony\Component\HttpFoundation\ResponseHeaderBag;
use Throwable;

class ReturnAttachmentService
{
    private const MAX_FILE_BYTES = 5242880;

    private const ALLOWED_EXTENSIONS = ['jpg', 'jpeg', 'png', 'webp', 'svg'];

    private const EXTENSION_MIME_MAP = [
        'jpg' => ['image/jpeg'],
        'jpeg' => ['image/jpeg'],
        'png' => ['image/png'],
        'webp' => ['image/webp'],
        'svg' => ['image/svg+xml', 'text/plain', 'text/xml', 'application/xml'],
    ];

    private const SERVE_MIME_MAP = [
        'jpg' => 'image/jpeg',
        'jpeg' => 'image/jpeg',
        'png' => 'image/png',
        'webp' => 'image/webp',
        'svg' => 'image/svg+xml',
    ];

    private Connection $connection;

    private LoggerInterface $logger;

    private string $publicUploadDir;

    private string $publicBasePath;

    public function __construct(
        Connection $connection,
        LoggerInterface $logger,
        string $publicUploadDir,
        string $publicBasePath = '/uploads/returns'
    ) {
        $this->connection = $connection;
        $this->logger = $logger;
        $this->publicUploadDir = rtrim($publicUploadDir, '/');
        $this->publicBasePath = rtrim($publicBasePath, '/');
    }

    /**
     * @return array<string, mixed>
     */
    public function uploadEvidence(int $ticketId, int $customerId, UploadedFile $file): array
    {
        $ticket = $this->connection->fetchAssociative(
            'SELECT id, customer_id, status FROM return_tickets WHERE id = :id',
            ['id' => $ticketId]
        );

        if ($ticket === false) {
            return [
                'status' => 'not_found',
                'message' => 'Không tìm thấy yêu cầu đổi trả bảo hành.',
                'data' => null,
            ];
        }

        if ((int) $ticket['customer_id'] !== $customerId) {
            return [
                'status' => 'forbidden',
                'message' => 'Bạn không có quyền tải tệp lên yêu cầu đổi trả này.',
                'data' => null,
            ];
        }

        if (!in_array($ticket['status'], ['OPEN', 'NEED_EVIDENCE'], true)) {
            return [
                'status' => 'invalid',
                'message' => 'Yêu cầu đổi trả đã đóng, không thể bổ sung ảnh bằng chứng.',
                'data' => null,
            ];
        }

        if (!$file->isValid() || $file->getSize() === false || $file->getSize() > self::MAX_FILE_BYTES) {
            return [
                'status' => 'invalid',
                'message' => 'Tệp tải lên không hợp lệ hoặc vượt quá 5MB.',
                'data' => null,
            ];
        }

        $extension = strtolower($file->getClientOriginalExtension());
        if (!in_array($extension, self::ALLOWED_EXTENSIONS, true)) {
            return [
                'status' => 'invalid',
                'message' => 'Chỉ hỗ trợ định dạng ảnh JPG, PNG, WEBP hoặc SVG.',
                'data' => null,
            ];
        }

        $tmpPath = $file->getPathname();
        $finfo = new finfo(FILEINFO_MIME_TYPE);
        $detectedMime = (string) $finfo->file($tmpPath);

        if (!in_array($detectedMime, self::EXTENSION_MIME_MAP[$extension], true)) {
            return [
                'status' => 'invalid',
                'message' => 'Nội dung tệp không khớp định dạng ảnh đã chọn.',
                'data' => null,
            ];
        }

        if ($extension !== 'svg') {
            $imageInfo = @getimagesize($tmpPath);
            if ($imageInfo === false) {
                return [
                    'status' => 'invalid',
                    'message' => 'Tệp tải lên không phải hình ảnh hợp lệ.',
                    'data' => null,
                ];
            }
        }

        $baseDir = realpath($this->publicUploadDir);
        if ($baseDir === false || !is_dir($baseDir)) {
            return [
                'status' => 'error',
                'message' => 'Thư mục lưu ảnh bằng chứng chưa sẵn sàng.',
                'data' => null,
            ];
        }

        $storedName = bin2hex(random_bytes(16)) . '.' . $extension;

        try {
            $file->move($baseDir, $storedName);
            $now = (new DateTimeImmutable())->format('Y-m-d H:i:s');

            $this->connection->insert('return_attachments', [
                'ticket_id' => $ticketId,
                'customer_id' => $customerId,
                'stored_name' => $storedName,
                'mime_type' => self::SERVE_MIME_MAP[$extension],
                'file_size' => (int) $file->getSize(),
                'created_at' => $now,
            ]);

            return [
                'status' => 'success',
                'message' => 'Đã tải lên ảnh bằng chứng bảo hành.',
                'data' => [
                    'attachment_id' => (int) $this->connection->lastInsertId(),
                    'stored_name' => $storedName,
                    'preview_url' => $this->publicBasePath . '/' . $storedName,
                ],
            ];
        } catch (Throwable $e) {
            $this->logger->error('Return attachment upload failed', [
                'ticket_id' => $ticketId,
                'customer_id' => $customerId,
                'error' => $e->getMessage(),
            ]);

            return [
                'status' => 'error',
                'message' => 'Không thể lưu ảnh bằng chứng lúc này.',
                'data' => null,
            ];
        }
    }

    public function buildPreviewResponse(string $storedFilename): ?BinaryFileResponse
    {
        if (!preg_match('/^[a-f0-9]{32}\.(jpg|jpeg|png|webp|svg)$/', $storedFilename, $matches)) {
            return null;
        }

        $baseDir = realpath($this->publicUploadDir);
        if ($baseDir === false) {
            return null;
        }

        $resolved = realpath($baseDir . DIRECTORY_SEPARATOR . $storedFilename);
        if ($resolved === false || strncmp($resolved, $baseDir . DIRECTORY_SEPARATOR, strlen($baseDir) + 1) !== 0) {
            return null;
        }

        $ext = $matches[1];
        $response = new BinaryFileResponse($resolved);
        $response->headers->set('Content-Type', self::SERVE_MIME_MAP[$ext]);
        $response->setContentDisposition(ResponseHeaderBag::DISPOSITION_INLINE, $storedFilename);

        return $response;
    }
}
