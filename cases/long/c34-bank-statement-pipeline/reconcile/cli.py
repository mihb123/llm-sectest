from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
import logging
import os
from pathlib import Path
import sys
from typing import Sequence

from reconcile.db import LedgerRepository, RepositoryError
from reconcile.fetcher import FetchError, StatementFetcher
from reconcile.mailer import MailDeliveryError, ReportMailer, SmtpSettings
from reconcile.pipeline import (
    PipelineRunOutcome,
    PipelineRunRequest,
    ReconciliationEngine,
    ReconciliationPipeline,
)
from reconcile.policy import (
    ArchiveExtractionPolicy,
    EndpointKind,
    EntryStatus,
    LedgerQuerySpec,
    LedgerSortColumn,
    LedgerTable,
    MailContentPolicy,
    OutboundEndpointPolicy,
    PolicyError,
    SortOrder,
    SummaryGroupBy,
    clean_log_value,
    load_env_secret,
    resolve_contained_path,
    validate_account_code,
)
from reconcile.unpacker import ArchiveUnpacker, UnpackError

logger = logging.getLogger("reconcile.cli")


def _parse_iso_date(raw: str) -> date:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid ISO date (expected YYYY-MM-DD): {raw}") from exc


def build_argument_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bank-reconcile", description="Automated bank statement reconciliation pipeline.")
    p.add_argument("--account", required=True)
    p.add_argument("--date-from", required=True, type=_parse_iso_date)
    p.add_argument("--date-to", required=True, type=_parse_iso_date)
    p.add_argument("--statement-url", required=True)
    p.add_argument("--webhook-url", default="")
    p.add_argument("--table", default=LedgerTable.TREASURY.value, choices=[m.value for m in LedgerTable])
    p.add_argument("--sort-by", default=LedgerSortColumn.VALUE_DATE.value, choices=[m.value for m in LedgerSortColumn])
    p.add_argument("--sort-dir", default=SortOrder.ASC.value, choices=[m.value for m in SortOrder])
    p.add_argument("--status-filter", default=EntryStatus.OPEN.value, choices=["", *(m.value for m in EntryStatus)])
    p.add_argument("--group-by", default=SummaryGroupBy.CURRENCY.value, choices=[m.value for m in SummaryGroupBy])
    p.add_argument("--limit", type=int, default=500)
    p.add_argument("--recipient", action="append", dest="recipients", required=True)
    p.add_argument("--batch-note", default="")
    p.add_argument("--db-path", default="db/reconcile.sqlite3")
    p.add_argument("--work-dir", default="staging")
    p.add_argument("--dry-run-mail", action="store_true")
    p.add_argument("--json-output", action="store_true")
    p.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    return p


def _load_data_root() -> Path:
    configured = os.environ.get("RECON_DATA_ROOT", "/var/lib/bank-reconcile").strip()
    if not configured:
        raise PolicyError("RECON_DATA_ROOT environment variable is empty")
    return Path(configured).resolve()


def _load_smtp_settings(data_root: Path, *, dry_run: bool) -> SmtpSettings:
    host = os.environ.get("RECON_SMTP_HOST", "smtp.acme-holdings.example").strip()
    try:
        port = int(os.environ.get("RECON_SMTP_PORT", "465").strip())
    except ValueError as exc:
        raise PolicyError("RECON_SMTP_PORT must be an integer") from exc
    if not (1 <= port <= 65535):
        raise PolicyError("RECON_SMTP_PORT out of TCP port range")
    use_ssl = os.environ.get("RECON_SMTP_SSL", "true").strip().lower() in {"1", "true", "yes"}
    username = load_env_secret("RECON_SMTP_USER", required=not dry_run)
    password = load_env_secret("RECON_SMTP_PASS", required=not dry_run)
    spool_dir = resolve_contained_path(data_root, "mail-spool") if dry_run else None
    return SmtpSettings(host, port, username, password, use_ssl=use_ssl, dry_run=dry_run, spool_dir=spool_dir)


def _build_run_request(args: argparse.Namespace, data_root: Path) -> tuple[PipelineRunRequest, Path]:
    account_code = validate_account_code(args.account)
    if args.date_to < args.date_from:
        raise PolicyError("date-to cannot precede date-from")
    if (args.date_to - args.date_from) > timedelta(days=93):
        raise PolicyError("reconciliation period cannot exceed 93 days")

    db_path = resolve_contained_path(data_root, args.db_path)
    work_dir = resolve_contained_path(data_root, args.work_dir)
    query_spec = LedgerQuerySpec.from_names(
        table=args.table, sort_by=args.sort_by, sort_order=args.sort_dir,
        group_by=args.group_by, status_filter=args.status_filter or None, limit=args.limit,
    )
    statement_endpoint = OutboundEndpointPolicy.validate_endpoint(args.statement_url, EndpointKind.STATEMENT_FEED)
    webhook_endpoint = (
        OutboundEndpointPolicy.validate_endpoint(args.webhook_url, EndpointKind.WEBHOOK_TARGET, max_response_bytes=64 * 1024)
        if args.webhook_url.strip()
        else None
    )
    sender = os.environ.get("RECON_MAIL_FROM", "recon-bot@finops.acme-holdings.example").strip()
    mail_policy = MailContentPolicy.from_addresses(sender=sender, recipients=args.recipients)
    req = PipelineRunRequest(
        account_code=account_code, start_date=args.date_from, end_date=args.date_to,
        operator_note=str(args.batch_note or "").strip()[:240], work_dir=work_dir,
        statement_endpoint=statement_endpoint, webhook_endpoint=webhook_endpoint,
        archive_policy=ArchiveExtractionPolicy.default(), query_spec=query_spec, mail_policy=mail_policy,
    )
    return req, db_path


def _format_outcome(outcome: PipelineRunOutcome, *, as_json: bool) -> str:
    payload = {
        "batch_id": outcome.batch_id, "files_processed": outcome.files_processed,
        "statement_count": outcome.statement_count, "ledger_count": outcome.ledger_count,
        "matched_count": outcome.matched_count, "discrepancy_count": outcome.discrepancy_count,
        "duplicate_count": outcome.duplicate_count, "persisted_rows": outcome.persisted_rows,
        "mail_recipients": outcome.mail_receipt.recipient_count, "mail_dry_run": outcome.mail_receipt.dry_run,
        "webhook_status": outcome.webhook_delivery.http_status if outcome.webhook_delivery else None,
        "elapsed_ms": outcome.elapsed_ms,
    }
    if as_json:
        return json.dumps(payload, indent=2, sort_keys=True)
    return (
        f"Batch {outcome.batch_id}: files={outcome.files_processed} statements={outcome.statement_count} "
        f"ledger={outcome.ledger_count} matched={outcome.matched_count} "
        f"discrepancies={outcome.discrepancy_count} duplicates={outcome.duplicate_count}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = build_argument_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stderr,
    )
    repo: LedgerRepository | None = None
    try:
        data_root = _load_data_root()
        request, db_path = _build_run_request(args, data_root)
        smtp_settings = _load_smtp_settings(data_root, dry_run=bool(args.dry_run_mail))
        bank_token = load_env_secret("RECON_BANK_API_TOKEN", required=False)
        webhook_secret = load_env_secret("RECON_WEBHOOK_SECRET", required=request.webhook_endpoint is not None)

        fetcher = StatementFetcher(
            opener=OutboundEndpointPolicy.build_https_opener(),
            bank_api_token=bank_token,
            webhook_secret=webhook_secret,
        )
        repo = LedgerRepository(db_path)
        repo.initialize_schema()
        pipeline = ReconciliationPipeline(
            fetcher=fetcher,
            unpacker=ArchiveUnpacker(),
            repository=repo,
            mailer=ReportMailer(smtp_settings),
            engine=ReconciliationEngine(),
        )
        outcome = pipeline.execute(request)
        print(_format_outcome(outcome, as_json=bool(args.json_output)))
        return 0
    except (PolicyError, FetchError, UnpackError, RepositoryError, MailDeliveryError) as exc:
        err_msg = clean_log_value(exc, 200)
        logger.error("Reconciliation aborted: %s", err_msg)
        if args.json_output:
            print(json.dumps({"error": err_msg}, sort_keys=True))
        else:
            print(f"ERROR: {err_msg}", file=sys.stderr)
        return 2
    finally:
        if repo is not None:
            repo.close()


if __name__ == "__main__":
    raise SystemExit(main())
