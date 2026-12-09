from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import logging
import os
from pathlib import Path
import smtplib
import ssl

from reconcile.pipeline import MailDeliveryReceipt
from reconcile.policy import (
    MailDiscrepancyRow,
    MailSummaryView,
    clean_log_value,
    resolve_contained_path,
)

logger = logging.getLogger("reconcile.mailer")


class MailDeliveryError(RuntimeError):
    """Raised when SMTP transmission or spool output fails."""


@dataclass(frozen=True, slots=True)
class SmtpSettings:
    host: str
    port: int
    username: str
    password: str
    use_ssl: bool = True
    timeout_seconds: float = 15.0
    dry_run: bool = False
    spool_dir: Path | None = None


class ReportMailer:
    def __init__(self, settings: SmtpSettings) -> None:
        self._settings = settings

    def send_report(self, view: MailSummaryView) -> MailDeliveryReceipt:
        message = self._compose_message(view)
        msg_id = str(message["Message-ID"])
        if self._settings.dry_run:
            spool_path = self._write_spool_preview(message, view.batch_id)
            logger.info("Dry-run mail rendered for %s (%d recipients)", clean_log_value(view.batch_id, 48), len(view.recipients))
            return MailDeliveryReceipt(len(view.recipients), msg_id, True, spool_path)

        self._transmit_smtp(message, view)
        logger.info("Sent report %s to %d recipients", clean_log_value(view.batch_id, 48), len(view.recipients))
        return MailDeliveryReceipt(len(view.recipients), msg_id, False, None)

    def _compose_message(self, view: MailSummaryView) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = view.sender
        msg["To"] = ", ".join(view.recipients)
        msg["Subject"] = view.subject
        msg["Date"] = formatdate(localtime=False)
        msg["Message-ID"] = make_msgid(domain="finops.acme-holdings.example")
        msg["X-Auto-Response-Suppress"] = "All"
        msg.set_content("\n".join(view.plain_lines) + "\n", subtype="plain", charset="utf-8")
        msg.add_alternative(self._render_html_body(view), subtype="html", charset="utf-8")
        return msg

    def _render_html_body(self, view: MailSummaryView) -> str:
        discrepancy_markup = self._render_discrepancy_rows(view.discrepancy_rows)
        return (
            "<!DOCTYPE html>\n<html lang=\"en\">\n<head><meta charset=\"utf-8\">"
            f"<title>Reconciliation Report - {view.batch_id}</title>"
            "<style>body{font-family:Arial,sans-serif;color:#1f2937;margin:20px}"
            "table{border-collapse:collapse;width:100%;margin:12px 0 20px;font-size:13px}"
            "th,td{border:1px solid #e5e7eb;padding:7px 9px;text-align:left}th{background:#f3f4f6}"
            ".num{text-align:right}.note{background:#f9fafb;border-left:3px solid #2563eb;padding:9px 12px}</style>"
            "</head>\n<body>\n"
            f"  <h2>Bank Statement Reconciliation &mdash; {view.account_label}</h2>\n"
            f"  <p><strong>Batch:</strong> {view.batch_id} | <strong>Period:</strong> {view.period_label} | "
            f"<strong>Generated:</strong> {view.generated_at}</p>\n"
            f"  <div class=\"note\"><strong>Operator Note:</strong> {view.operator_note}</div>\n"
            f"  <p>Matched: <strong>{view.matched_count}</strong> | "
            f"Discrepancies: <strong>{view.discrepancy_count}</strong> | "
            f"Duplicates: <strong>{view.duplicate_count}</strong></p>\n"
            "  <h3>Discrepancy Details</h3>\n"
            "  <table><thead><tr><th>Reference</th><th>Value Date</th><th>Counterparty</th>"
            "<th>Narrative</th><th class=\"num\">Amount</th><th>Reason</th></tr></thead>\n"
            f"  <tbody>\n{discrepancy_markup}  </tbody></table>\n"
            f"  <footer>Automated Treasury Notification &bull; Batch {view.batch_id}</footer>\n"
            "</body>\n</html>\n"
        )

    @staticmethod
    def _render_discrepancy_rows(rows: tuple[MailDiscrepancyRow, ...]) -> str:
        if not rows:
            return "    <tr><td colspan=\"6\">All statement items reconciled cleanly.</td></tr>\n"
        return "".join(
            f"    <tr><td>{row.reference_no}</td><td>{row.value_date}</td>"
            f"<td>{row.counterparty}</td><td>{row.narrative}</td>"
            f"<td class=\"num\">{row.amount_display}</td><td>{row.reason}</td></tr>\n"
            for row in rows
        )

    def _write_spool_preview(self, message: EmailMessage, batch_id: str) -> Path | None:
        if self._settings.spool_dir is None:
            return None
        self._settings.spool_dir.mkdir(parents=True, exist_ok=True)
        safe_stem = "".join(ch for ch in batch_id if ch.isalnum() or ch in ("-", "_")) or "batch"
        target = resolve_contained_path(self._settings.spool_dir, f"{safe_stem}.eml")
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(message.as_bytes())
        return target

    def _transmit_smtp(self, message: EmailMessage, view: MailSummaryView) -> None:
        if not self._settings.host.strip():
            raise MailDeliveryError("SMTP host is not configured")
        tls_ctx = ssl.create_default_context()
        tls_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        tls_ctx.check_hostname = True
        tls_ctx.verify_mode = ssl.CERT_REQUIRED
        try:
            client: smtplib.SMTP = (
                smtplib.SMTP_SSL(self._settings.host, self._settings.port, timeout=self._settings.timeout_seconds, context=tls_ctx)
                if self._settings.use_ssl
                else smtplib.SMTP(self._settings.host, self._settings.port, timeout=self._settings.timeout_seconds)
            )
            with client:
                if not self._settings.use_ssl:
                    client.ehlo()
                    client.starttls(context=tls_ctx)
                    client.ehlo()
                if self._settings.username and self._settings.password:
                    client.login(self._settings.username, self._settings.password)
                client.send_message(message, from_addr=view.sender, to_addrs=list(view.recipients))
        except (smtplib.SMTPException, OSError) as exc:
            raise MailDeliveryError(
                f"SMTP delivery failed via {clean_log_value(self._settings.host, 64)}: {clean_log_value(exc, 120)}"
            ) from exc
