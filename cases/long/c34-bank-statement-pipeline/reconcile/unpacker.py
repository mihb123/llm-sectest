from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import logging
from pathlib import Path
import shutil
import tarfile
import tempfile

from reconcile.pipeline import (
    ParsedStatementBundle,
    StatementLine,
    ZERO_DECIMAL_CURRENCIES,
    compute_line_fingerprint,
)
from reconcile.policy import ArchiveExtractionPolicy, PolicyError, clean_log_value

logger = logging.getLogger("reconcile.unpacker")

_MAX_PARSED_ROWS = 50_000
_DATE_FORMATS: tuple[str, ...] = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y%m%d")


class UnpackError(RuntimeError):
    """Raised when a bank statement archive cannot be unpacked or parsed."""


def _parse_date(raw: str) -> date:
    text = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise UnpackError(f"unrecognized statement date: {clean_log_value(text, 32)}")


def _parse_currency(raw: str) -> str:
    code = raw.strip().upper()
    if len(code) != 3 or not code.isalpha():
        raise UnpackError(f"invalid ISO currency code: {clean_log_value(code, 16)}")
    return code


def _to_minor_units(amount_text: str, currency: str, direction: str = "") -> int:
    cleaned = amount_text.strip().replace(",", "").replace(" ", "")
    if not cleaned:
        raise UnpackError("missing transaction amount")
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise UnpackError(f"invalid decimal amount: {clean_log_value(amount_text, 32)}") from exc
    if not dec.is_finite():
        raise UnpackError("non-finite transaction amount")
    scale = Decimal("1") if currency in ZERO_DECIMAL_CURRENCIES else Decimal("100")
    minor = int((dec * scale).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    d = direction.strip().upper()
    if d in {"D", "DR", "DEBIT"} and minor > 0:
        return -minor
    if d in {"C", "CR", "CREDIT"} and minor < 0:
        return -minor
    return minor


def _clip(raw: object, limit: int = 320) -> str:
    text = str(raw or "").replace("\x00", "").strip()
    return text if len(text) <= limit else text[:limit]


class ArchiveUnpacker:
    def __init__(self, *, max_rows: int = _MAX_PARSED_ROWS) -> None:
        self._max_rows = max(1, min(int(max_rows), 200_000))

    def extract_and_parse(
        self,
        archive_path: Path,
        staging_root: Path,
        policy: ArchiveExtractionPolicy,
        account_code: str,
    ) -> ParsedStatementBundle:
        policy.validate_archive_file(archive_path)
        staging_root.mkdir(parents=True, exist_ok=True)
        extract_dir = Path(tempfile.mkdtemp(prefix="extract_", dir=staging_root))
        extract_dir.chmod(0o700)
        try:
            self._unpack_tar(archive_path, extract_dir, policy)
            return self._parse_extracted_tree(extract_dir, account_code, policy)
        finally:
            shutil.rmtree(extract_dir, ignore_errors=True)

    def _unpack_tar(self, archive_path: Path, extract_dir: Path, policy: ArchiveExtractionPolicy) -> None:
        member_filter = policy.build_member_filter()
        try:
            with tarfile.open(name=archive_path, mode="r:*") as tf:
                tf.extractall(path=extract_dir, filter=member_filter)
        except (tarfile.TarError, PolicyError, OSError) as exc:
            raise UnpackError(f"archive extraction rejected: {clean_log_value(exc, 120)}") from exc

    def _parse_extracted_tree(
        self, extract_dir: Path, account_code: str, policy: ArchiveExtractionPolicy
    ) -> ParsedStatementBundle:
        root = extract_dir.resolve()
        files: list[Path] = []
        for entry in sorted(root.rglob("*")):
            if entry.is_symlink() or not entry.resolve().is_relative_to(root):
                raise UnpackError("invalid entry encountered in staging area")
            if entry.is_file():
                if entry.suffix.lower() not in policy.allowed_member_suffixes:
                    raise UnpackError(f"unexpected file suffix: {entry.suffix}")
                if entry.stat().st_size > policy.max_member_bytes:
                    raise UnpackError(f"extracted file exceeds size limit: {entry.name}")
                files.append(entry)
        if not files:
            raise UnpackError("statement archive contained no supported statement files")

        all_lines: list[StatementLine] = []
        processed: list[str] = []
        for file_path in files:
            rel = file_path.relative_to(root).as_posix()
            remaining = self._max_rows - len(all_lines)
            if remaining <= 0:
                raise UnpackError(f"statement rows exceed limit of {self._max_rows}")
            all_lines.extend(self._parse_csv(file_path, rel, account_code, remaining))
            processed.append(rel)

        logger.info("Parsed %d statement lines from %d archive files", len(all_lines), len(processed))
        return ParsedStatementBundle(tuple(processed), tuple(all_lines))

    def _parse_csv(self, file_path: Path, rel_name: str, account_code: str, max_rows: int) -> list[StatementLine]:
        rows: list[StatementLine] = []
        with file_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None:
                raise UnpackError(f"CSV file {rel_name} is missing headers")
            headers = {h.strip().lower() for h in reader.fieldnames if h}
            if not {"value_date", "amount", "currency"}.issubset(headers):
                raise UnpackError(f"CSV file {rel_name} missing required columns")
            for idx, raw_row in enumerate(reader, start=2):
                if len(rows) >= max_rows:
                    raise UnpackError(f"CSV {rel_name} exceeds row limit")
                low = {k.strip().lower(): (v or "") for k, v in raw_row.items() if k}
                if _clip(low.get("account_code") or account_code, 32).upper() != account_code:
                    continue
                val_d = _parse_date(low["value_date"])
                cur = _parse_currency(low["currency"])
                amt = _to_minor_units(low["amount"], cur, low.get("dc_indicator", ""))
                ref = _clip(low.get("reference_no"), 64)
                cpty = _clip(low.get("counterparty"), 160)
                narr = _clip(low.get("narrative"), 320)
                fp = compute_line_fingerprint(account_code, val_d, ref, cur, amt, cpty)
                rows.append(
                    StatementLine(rel_name, idx, account_code, val_d, ref, cpty, narr, cur, amt, fp)
                )
        return rows
