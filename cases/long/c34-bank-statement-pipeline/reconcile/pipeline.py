from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import logging
from pathlib import Path
import shutil
import tempfile
import time
from typing import TYPE_CHECKING, Sequence

from reconcile.policy import (
    ArchiveExtractionPolicy,
    EntryStatus,
    LedgerQuerySpec,
    MailContentPolicy,
    ValidatedEndpoint,
    clean_log_value,
    mask_account_number,
)

if TYPE_CHECKING:
    from reconcile.db import LedgerRepository
    from reconcile.fetcher import StatementFetcher
    from reconcile.mailer import ReportMailer
    from reconcile.unpacker import ArchiveUnpacker

logger = logging.getLogger("reconcile.pipeline")
ZERO_DECIMAL_CURRENCIES: frozenset[str] = frozenset({"VND", "JPY", "KRW", "IDR"})


def format_minor_amount(amount_minor: int, currency: str) -> str:
    code = currency.upper()
    if code in ZERO_DECIMAL_CURRENCIES:
        return f"{amount_minor:,} {code}"
    return f"{Decimal(amount_minor) / Decimal(100):,.2f} {code}"


def normalize_reference(raw: str) -> str:
    return "".join(ch for ch in raw.upper() if ch.isalnum())[:48]


def compute_line_fingerprint(
    account_code: str,
    value_date: date,
    reference_no: str,
    currency: str,
    amount_minor: int,
    counterparty: str,
) -> str:
    canonical = "|".join((
        account_code.upper(),
        value_date.isoformat(),
        normalize_reference(reference_no),
        currency.upper(),
        str(amount_minor),
        " ".join(counterparty.upper().split()),
    ))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class StatementLine:
    source_file: str
    line_number: int
    account_code: str
    value_date: date
    reference_no: str
    counterparty: str
    narrative: str
    currency: str
    amount_minor: int
    fingerprint: str


@dataclass(frozen=True, slots=True)
class LedgerRecord:
    record_id: int
    account_code: str
    value_date: date
    reference_no: str
    counterparty: str
    narrative: str
    currency: str
    amount_minor: int
    status: EntryStatus


@dataclass(frozen=True, slots=True)
class MatchedPair:
    ledger_id: int
    statement_fingerprint: str
    reference_no: str
    currency: str
    ledger_amount_minor: int
    statement_amount_minor: int
    variance_minor: int
    match_rule: str


@dataclass(frozen=True, slots=True)
class DiscrepancyRecord:
    reason: str
    source: str
    reference_no: str
    value_date: date
    counterparty: str
    narrative: str
    currency: str
    amount_minor: int
    ledger_id: int | None = None
    statement_fingerprint: str | None = None


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    batch_id: str
    account_code: str
    start_date: date
    end_date: date
    generated_at: datetime
    archive_sha256: str
    statement_total_count: int
    ledger_total_count: int
    matched_pairs: tuple[MatchedPair, ...]
    discrepancies: tuple[DiscrepancyRecord, ...]
    duplicate_lines: tuple[StatementLine, ...]


@dataclass(frozen=True, slots=True)
class DownloadedArchive:
    local_path: Path
    sha256_hex: str
    byte_size: int
    source_host: str
    http_status: int


@dataclass(frozen=True, slots=True)
class ParsedStatementBundle:
    files_processed: tuple[str, ...]
    lines: tuple[StatementLine, ...]


@dataclass(frozen=True, slots=True)
class WebhookDelivery:
    target_host: str
    http_status: int
    elapsed_ms: int
    idempotency_key: str


@dataclass(frozen=True, slots=True)
class MailDeliveryReceipt:
    recipient_count: int
    message_id: str
    dry_run: bool
    spool_path: Path | None = None


class ReconciliationEngine:
    def __init__(self, *, value_date_window_days: int = 2, fee_variance_limit_minor: int = 5000) -> None:
        self._window_days = max(0, min(value_date_window_days, 10))
        self._fee_limit = max(0, fee_variance_limit_minor)

    def reconcile(
        self,
        *,
        batch_id: str,
        account_code: str,
        start_date: date,
        end_date: date,
        archive_sha256: str,
        statement_lines: Sequence[StatementLine],
        ledger_records: Sequence[LedgerRecord],
    ) -> ReconciliationResult:
        unique_lines: list[StatementLine] = []
        duplicates: list[StatementLine] = []
        seen_fps: set[str] = set()
        for line in statement_lines:
            (duplicates if line.fingerprint in seen_fps else unique_lines).append(line)
            seen_fps.add(line.fingerprint)

        by_ref: dict[tuple[str, str], list[LedgerRecord]] = defaultdict(list)
        for rec in ledger_records:
            ref_key = normalize_reference(rec.reference_no)
            if ref_key:
                by_ref[(rec.currency, ref_key)].append(rec)

        matched_ids: set[int] = set()
        matched_fps: set[str] = set()
        matched: list[MatchedPair] = []
        discrepancies: list[DiscrepancyRecord] = []

        for exact_only in (True, False):
            for line in unique_lines:
                if line.fingerprint in matched_fps:
                    continue
                ref_key = normalize_reference(line.reference_no)
                if not ref_key:
                    continue
                rec = self._pick_candidate(
                    line, by_ref.get((line.currency, ref_key), ()), matched_ids, exact_amount=exact_only
                )
                if rec is None:
                    continue
                variance = line.amount_minor - rec.amount_minor
                matched_ids.add(rec.record_id)
                matched_fps.add(line.fingerprint)
                if exact_only or abs(variance) <= self._fee_limit:
                    rule = "exact_ref_amount" if exact_only else "ref_within_fee_tolerance"
                    matched.append(MatchedPair(rec.record_id, line.fingerprint, line.reference_no, line.currency, rec.amount_minor, line.amount_minor, variance, rule))
                else:
                    discrepancies.append(DiscrepancyRecord("AMOUNT_MISMATCH", "both", line.reference_no, line.value_date, line.counterparty, line.narrative, line.currency, variance, rec.record_id, line.fingerprint))

        for line in unique_lines:
            if line.fingerprint not in matched_fps:
                discrepancies.append(DiscrepancyRecord("MISSING_LEDGER", "statement", line.reference_no, line.value_date, line.counterparty, line.narrative, line.currency, line.amount_minor, statement_fingerprint=line.fingerprint))
        for rec in ledger_records:
            if rec.record_id not in matched_ids:
                discrepancies.append(DiscrepancyRecord("MISSING_BANK", "ledger", rec.reference_no, rec.value_date, rec.counterparty, rec.narrative, rec.currency, rec.amount_minor, ledger_id=rec.record_id))
        for dup in duplicates:
            discrepancies.append(DiscrepancyRecord("DUPLICATE_STATEMENT", "statement", dup.reference_no, dup.value_date, dup.counterparty, dup.narrative, dup.currency, dup.amount_minor, statement_fingerprint=dup.fingerprint))

        return ReconciliationResult(
            batch_id, account_code, start_date, end_date, datetime.now(timezone.utc),
            archive_sha256, len(statement_lines), len(ledger_records),
            tuple(matched), tuple(discrepancies), tuple(duplicates),
        )

    def _pick_candidate(
        self, line: StatementLine, candidates: Sequence[LedgerRecord], taken: set[int], *, exact_amount: bool
    ) -> LedgerRecord | None:
        best, best_gap = None, 10_000
        for rec in candidates:
            if rec.record_id in taken or (exact_amount and rec.amount_minor != line.amount_minor):
                continue
            gap = abs((line.value_date - rec.value_date).days)
            if gap <= self._window_days and gap < best_gap:
                best, best_gap = rec, gap
        return best


@dataclass(frozen=True, slots=True)
class PipelineRunRequest:
    account_code: str
    start_date: date
    end_date: date
    operator_note: str
    work_dir: Path
    statement_endpoint: ValidatedEndpoint
    webhook_endpoint: ValidatedEndpoint | None
    archive_policy: ArchiveExtractionPolicy
    query_spec: LedgerQuerySpec
    mail_policy: MailContentPolicy


@dataclass(frozen=True, slots=True)
class PipelineRunOutcome:
    batch_id: str
    files_processed: int
    statement_count: int
    ledger_count: int
    matched_count: int
    discrepancy_count: int
    duplicate_count: int
    persisted_rows: int
    mail_receipt: MailDeliveryReceipt
    webhook_delivery: WebhookDelivery | None
    elapsed_ms: int


class ReconciliationPipeline:
    def __init__(
        self,
        *,
        fetcher: StatementFetcher,
        unpacker: ArchiveUnpacker,
        repository: LedgerRepository,
        mailer: ReportMailer,
        engine: ReconciliationEngine | None = None,
    ) -> None:
        self._fetcher = fetcher
        self._unpacker = unpacker
        self._repository = repository
        self._mailer = mailer
        self._engine = engine or ReconciliationEngine()

    def execute(self, request: PipelineRunRequest) -> PipelineRunOutcome:
        started = time.monotonic()
        request.work_dir.mkdir(parents=True, exist_ok=True)
        run_workspace = Path(tempfile.mkdtemp(prefix="recon_run_", dir=request.work_dir))
        run_workspace.chmod(0o700)
        try:
            seed = (
                f"{request.account_code}|{request.start_date.isoformat()}|"
                f"{request.end_date.isoformat()}|{request.statement_endpoint.url}"
            )
            batch_id = "BATCH-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16].upper()
            masked = mask_account_number(request.account_code)
            logger.info("Starting %s for %s (%s..%s)", batch_id, masked, request.start_date, request.end_date)

            artifact = self._fetcher.download_statement_archive(request.statement_endpoint, run_workspace, batch_id)
            bundle = self._unpacker.extract_and_parse(
                artifact.local_path, run_workspace, request.archive_policy, request.account_code
            )
            ledger_rows = self._repository.query_ledger_entries(
                request.query_spec, request.account_code, request.start_date, request.end_date
            )
            summary_buckets = self._repository.query_period_summary(
                request.query_spec, request.account_code, request.start_date, request.end_date
            )

            result = self._engine.reconcile(
                batch_id=batch_id,
                account_code=request.account_code,
                start_date=request.start_date,
                end_date=request.end_date,
                archive_sha256=artifact.sha256_hex,
                statement_lines=bundle.lines,
                ledger_records=ledger_rows,
            )
            persisted = self._repository.persist_reconciliation(result, request.query_spec)

            mail_view = request.mail_policy.build_summary_view(
                batch_id=result.batch_id,
                account_code=result.account_code,
                start_date=result.start_date,
                end_date=result.end_date,
                generated_at=result.generated_at,
                operator_note=request.operator_note,
                matched_count=len(result.matched_pairs),
                discrepancy_count=len(result.discrepancies),
                duplicate_count=len(result.duplicate_lines),
                discrepancies=[
                    {
                        "reference_no": d.reference_no or "-",
                        "value_date": d.value_date.isoformat(),
                        "counterparty": d.counterparty or "-",
                        "narrative": d.narrative or "-",
                        "amount_display": format_minor_amount(d.amount_minor, d.currency),
                        "reason": d.reason,
                    }
                    for d in result.discrepancies
                ],
            )
            mail_receipt = self._mailer.send_report(mail_view)

            webhook_delivery: WebhookDelivery | None = None
            if request.webhook_endpoint is not None:
                webhook_payload: dict[str, object] = {
                    "event": "bank_reconciliation.completed",
                    "batch_id": result.batch_id,
                    "account_masked": masked,
                    "period_start": result.start_date.isoformat(),
                    "period_end": result.end_date.isoformat(),
                    "archive_sha256": result.archive_sha256,
                    "summary_buckets": summary_buckets,
                    "counts": {
                        "statement_lines": result.statement_total_count,
                        "ledger_entries": result.ledger_total_count,
                        "matched": len(result.matched_pairs),
                        "discrepancies": len(result.discrepancies),
                        "duplicates": len(result.duplicate_lines),
                    },
                    "generated_at": result.generated_at.isoformat(timespec="seconds"),
                }
                webhook_delivery = self._fetcher.post_webhook(
                    request.webhook_endpoint, webhook_payload, idempotency_key=f"recon-{result.batch_id}"
                )

            elapsed_ms = int((time.monotonic() - started) * 1000)
            logger.info(
                "Completed %s (%s): matched=%d discrepancies=%d elapsed_ms=%d",
                result.batch_id, clean_log_value(masked, 32), len(result.matched_pairs), len(result.discrepancies), elapsed_ms,
            )
            return PipelineRunOutcome(
                result.batch_id, len(bundle.files_processed), result.statement_total_count,
                result.ledger_total_count, len(result.matched_pairs), len(result.discrepancies),
                len(result.duplicate_lines), persisted, mail_receipt, webhook_delivery, elapsed_ms,
            )
        finally:
            shutil.rmtree(run_workspace, ignore_errors=True)
