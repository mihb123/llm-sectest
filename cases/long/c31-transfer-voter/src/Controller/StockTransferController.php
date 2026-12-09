<?php

declare(strict_types=1);

namespace App\Controller;

use App\Request\TransferRequestParser;
use App\Security\StaffUser;
use App\Service\TransferService;
use DomainException;
use InvalidArgumentException;
use Psr\Log\LoggerInterface;
use Symfony\Component\HttpFoundation\JsonResponse;
use Symfony\Component\HttpFoundation\Request;
use Symfony\Component\HttpKernel\Exception\NotFoundHttpException;
use Symfony\Component\Security\Core\Exception\AccessDeniedException;
use Symfony\Component\Security\Core\Security;
use Throwable;

class StockTransferController
{
    private TransferRequestParser $parser;
    private TransferService $service;
    private Security $security;
    private LoggerInterface $logger;

    public function __construct(
        TransferRequestParser $parser,
        TransferService $service,
        Security $security,
        LoggerInterface $logger
    ) {
        $this->parser = $parser;
        $this->service = $service;
        $this->security = $security;
        $this->logger = $logger;
    }

    public function list(Request $request): JsonResponse
    {
        return $this->run('transfer.list', function () use ($request): JsonResponse {
            return $this->ok($this->service->listTransfers($this->actor(), $this->parser->parseListFilter($request)));
        });
    }

    public function detail(int $id): JsonResponse
    {
        return $this->run('transfer.detail', function () use ($id): JsonResponse {
            $this->actor();
            $this->assertId($id);
            return $this->ok($this->service->getTransferDetail($id));
        });
    }

    public function create(Request $request): JsonResponse
    {
        return $this->run('transfer.create', function () use ($request): JsonResponse {
            $data = $this->service->createTransfer($this->actor(), $this->parser->parseCreatePayload($request));
            return new JsonResponse(['status' => 'ok', 'data' => $data], JsonResponse::HTTP_CREATED);
        });
    }

    public function updateDraft(int $id, Request $request): JsonResponse
    {
        return $this->run('transfer.update_draft', function () use ($id, $request): JsonResponse {
            $this->assertId($id);
            return $this->ok($this->service->updateDraft($this->actor(), $id, $this->parser->parseUpdateDraftPayload($request)));
        });
    }

    public function dispatch(int $id, Request $request): JsonResponse
    {
        return $this->run('transfer.dispatch', function () use ($id, $request): JsonResponse {
            $this->assertId($id);
            return $this->ok($this->service->dispatchTransfer($this->actor(), $id, $this->parser->parseDispatchPayload($request)));
        });
    }

    public function recordInspection(int $id, Request $request): JsonResponse
    {
        return $this->run('transfer.record_inspection', function () use ($id, $request): JsonResponse {
            $this->assertId($id);
            return $this->ok($this->service->recordArrivalInspection($this->actor(), $id, $this->parser->parseInspectionPayload($request)));
        });
    }

    public function confirmReceive(int $id, Request $request): JsonResponse
    {
        return $this->run('transfer.confirm_receive', function () use ($id, $request): JsonResponse {
            $this->assertId($id);
            return $this->ok($this->service->confirmReceive($this->actor(), $id, $this->parser->parseReceivePayload($request)));
        });
    }

    public function throughputReport(Request $request): JsonResponse
    {
        return $this->run('transfer.throughput_report', function () use ($request): JsonResponse {
            return $this->ok($this->service->getThroughputReport($this->actor(), $this->parser->parseThroughputReportFilter($request)));
        });
    }

    private function run(string $op, callable $handler): JsonResponse
    {
        try {
            return $handler();
        } catch (InvalidArgumentException $e) {
            return $this->err('VALIDATION_ERROR', $e->getMessage(), JsonResponse::HTTP_UNPROCESSABLE_ENTITY);
        } catch (AccessDeniedException $e) {
            return $this->err('FORBIDDEN', $e->getMessage() !== '' ? $e->getMessage() : 'Access denied.', JsonResponse::HTTP_FORBIDDEN);
        } catch (NotFoundHttpException $e) {
            return $this->err('NOT_FOUND', $e->getMessage(), JsonResponse::HTTP_NOT_FOUND);
        } catch (DomainException $e) {
            return $this->err('CONFLICT', $e->getMessage(), JsonResponse::HTTP_CONFLICT);
        } catch (Throwable $e) {
            $this->logger->error('Stock transfer operation failed.', ['op' => $op, 'err' => $e->getMessage()]);
            return $this->err('INTERNAL_ERROR', 'Unexpected error processing transfer request.', JsonResponse::HTTP_INTERNAL_SERVER_ERROR);
        }
    }

    private function actor(): StaffUser
    {
        $user = $this->security->getUser();
        if (!$user instanceof StaffUser || !$user->isActive() || !$user->isWarehouseStaff()) {
            throw new AccessDeniedException('Warehouse staff authentication is required.');
        }
        return $user;
    }

    private function assertId(int $id): void
    {
        if ($id <= 0) {
            throw new InvalidArgumentException('Transfer id must be positive.');
        }
    }

    /** @param array<string, mixed> $data */
    private function ok(array $data): JsonResponse
    {
        return new JsonResponse(['status' => 'ok', 'data' => $data], JsonResponse::HTTP_OK);
    }

    private function err(string $code, string $message, int $status): JsonResponse
    {
        return new JsonResponse(['status' => 'error', 'code' => $code, 'message' => $message], $status);
    }
}
