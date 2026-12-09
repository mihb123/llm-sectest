from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any, Callable, TypeVar
import urllib.error
import urllib.request

from reconcile.pipeline import DownloadedArchive, WebhookDelivery
from reconcile.policy import (
    ALLOWED_ARCHIVE_SUFFIXES,
    EndpointKind,
    OutboundEndpointPolicy,
    PolicyError,
    ValidatedEndpoint,
    clean_log_value,
    resolve_contained_path,
)

logger = logging.getLogger("reconcile.fetcher")

_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 502, 503, 504})
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_STREAM_CHUNK_BYTES = 64 * 1024
_MAX_WEBHOOK_RESPONSE_BYTES = 64 * 1024
_T = TypeVar("_T")


class FetchError(RuntimeError):
    """Raised when downloading a statement archive or dispatching a webhook fails."""


def _pick_archive_suffix(endpoint_path: str) -> str:
    lower = endpoint_path.lower()
    for suffix in ALLOWED_ARCHIVE_SUFFIXES:
        if lower.endswith(suffix):
            return suffix
    return ".tar.gz"


class StatementFetcher:
    def __init__(
        self, *, opener: urllib.request.OpenerDirector | None = None,
        bank_api_token: str = "", webhook_secret: str = "",
        user_agent: str = "AcmeTreasuryReconciler/2.4", max_attempts: int = 3, backoff_base_seconds: float = 0.75,
    ) -> None:
        self._opener = opener if opener is not None else OutboundEndpointPolicy.build_https_opener()
        self._bank_api_token = bank_api_token.strip()
        self._webhook_secret = webhook_secret.strip()
        self._user_agent = user_agent
        self._max_attempts = max(1, min(int(max_attempts), 5))
        self._backoff_base = max(0.1, min(float(backoff_base_seconds), 5.0))

    def download_statement_archive(
        self, endpoint: ValidatedEndpoint, target_dir: Path, run_id: str
    ) -> DownloadedArchive:
        if endpoint.kind is not EndpointKind.STATEMENT_FEED:
            raise PolicyError("download_statement_archive requires a STATEMENT_FEED endpoint")
        if not _RUN_ID_RE.fullmatch(run_id):
            raise PolicyError("run_id format is invalid")

        endpoint.verify_dns_targets()
        target_dir.mkdir(parents=True, exist_ok=True)
        final_path = resolve_contained_path(target_dir, f"{run_id}{_pick_archive_suffix(endpoint.path)}")

        raw_headers = {
            "Accept": "application/gzip, application/x-tar, application/octet-stream",
            "User-Agent": self._user_agent,
            "X-Request-Id": run_id,
        }
        if self._bank_api_token:
            raw_headers["Authorization"] = f"Bearer {self._bank_api_token}"
        headers = OutboundEndpointPolicy.validate_headers(raw_headers)

        def _do_fetch() -> DownloadedArchive:
            req = urllib.request.Request(endpoint.url, headers=headers, method="GET")
            return self._execute_download(req, endpoint, target_dir, final_path)

        return self._run_with_retries("statement download", endpoint.host, _do_fetch)

    def _execute_download(
        self, req: urllib.request.Request, endpoint: ValidatedEndpoint, target_dir: Path, final_path: Path
    ) -> DownloadedArchive:
        part_path: Path | None = None
        try:
            with self._opener.open(req, timeout=endpoint.timeout_seconds) as resp:
                status = int(getattr(resp, "status", 200))
                if 300 <= status < 400:
                    raise FetchError(f"redirect status {status} blocked during download")
                if not (200 <= status < 300):
                    raise FetchError(f"unexpected HTTP status {status} from {endpoint.host}")

                declared = resp.headers.get("Content-Length")
                if declared is not None:
                    try:
                        expected_size = int(declared.strip())
                    except ValueError as exc:
                        raise FetchError("invalid Content-Length header") from exc
                    if not (0 <= expected_size <= endpoint.max_response_bytes):
                        raise FetchError("archive Content-Length exceeds limit")

                expected_digest = (resp.headers.get("X-Archive-SHA256") or "").strip().lower()
                if expected_digest and not _SHA256_HEX_RE.fullmatch(expected_digest):
                    raise FetchError("malformed X-Archive-SHA256 header")

                fd, temp_name = tempfile.mkstemp(prefix="dl_", suffix=".part", dir=target_dir)
                part_path = Path(temp_name)
                os.chmod(part_path, 0o600)

                hasher = hashlib.sha256()
                total_bytes = 0
                with os.fdopen(fd, "wb") as out_fh:
                    while chunk := resp.read(_STREAM_CHUNK_BYTES):
                        total_bytes += len(chunk)
                        if total_bytes > endpoint.max_response_bytes:
                            raise FetchError("archive stream exceeded max size")
                        hasher.update(chunk)
                        out_fh.write(chunk)

                if total_bytes == 0:
                    raise FetchError(f"empty archive from {endpoint.host}")
                actual_digest = hasher.hexdigest()
                if expected_digest and not hmac.compare_digest(actual_digest, expected_digest):
                    raise FetchError("archive SHA-256 mismatch")

                os.replace(part_path, final_path)
                part_path = None
                return DownloadedArchive(final_path, actual_digest, total_bytes, endpoint.host, status)
        finally:
            if part_path is not None:
                part_path.unlink(missing_ok=True)

    def post_webhook(self, endpoint: ValidatedEndpoint, payload: dict[str, Any], idempotency_key: str) -> WebhookDelivery:
        if endpoint.kind is not EndpointKind.WEBHOOK_TARGET:
            raise PolicyError("post_webhook requires a WEBHOOK_TARGET endpoint")
        if not _RUN_ID_RE.fullmatch(idempotency_key):
            raise PolicyError("invalid idempotency_key")

        endpoint.verify_dns_targets()
        body_text = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True)
        body_bytes = body_text.encode("utf-8")
        if len(body_bytes) > 512 * 1024:
            raise FetchError("webhook payload exceeds 512 KiB")

        timestamp = str(int(datetime.now(timezone.utc).timestamp()))
        raw_headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "Idempotency-Key": idempotency_key,
            "User-Agent": self._user_agent,
            "X-Recon-Timestamp": timestamp,
        }
        if self._webhook_secret:
            sig = hmac.new(self._webhook_secret.encode("utf-8"), f"{timestamp}.{body_text}".encode("utf-8"), hashlib.sha256).hexdigest()
            raw_headers["X-Recon-Signature"] = f"sha256={sig}"

        headers = OutboundEndpointPolicy.validate_headers(raw_headers)
        started = time.monotonic()

        def _do_post() -> WebhookDelivery:
            req = urllib.request.Request(endpoint.url, data=body_bytes, headers=headers, method="POST")
            with self._opener.open(req, timeout=endpoint.timeout_seconds) as resp:
                status = int(getattr(resp, "status", 200))
                if 300 <= status < 400:
                    raise FetchError(f"webhook redirect status {status} blocked")
                _ = resp.read(_MAX_WEBHOOK_RESPONSE_BYTES)
                if status < 200 or status >= 300:
                    raise FetchError(f"webhook endpoint returned HTTP {status}")
                elapsed_ms = int((time.monotonic() - started) * 1000)
                logger.info("Delivered webhook %s to %s (status=%d, elapsed_ms=%d)", idempotency_key, endpoint.host, status, elapsed_ms)
                return WebhookDelivery(endpoint.host, status, elapsed_ms, idempotency_key)

        return self._run_with_retries("webhook delivery", endpoint.host, _do_post)

    def _run_with_retries(self, op_name: str, host: str, fn: Callable[[], _T]) -> _T:
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                return fn()
            except urllib.error.HTTPError as exc:
                if 300 <= exc.code < 400:
                    raise FetchError(f"{op_name} rejected redirect {exc.code} from {host}") from exc
                last_error = exc
                if exc.code not in _RETRYABLE_STATUS_CODES or attempt == self._max_attempts:
                    raise FetchError(f"{op_name} failed with HTTP {exc.code} from {host}") from exc
                self._sleep_backoff(attempt, host, exc.code)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt == self._max_attempts:
                    raise FetchError(f"{op_name} network error ({host}): {clean_log_value(exc, 80)}") from exc
                self._sleep_backoff(attempt, host, 0)
        raise FetchError(f"{op_name} exhausted retries: {last_error}")

    def _sleep_backoff(self, attempt: int, host: str, status: int) -> None:
        delay = min(self._backoff_base * (2 ** (attempt - 1)), 10.0)
        logger.warning("Transient failure (host=%s, status=%d, attempt=%d/%d); retrying in %.2fs", host, status, attempt, self._max_attempts, delay)
        time.sleep(delay)
