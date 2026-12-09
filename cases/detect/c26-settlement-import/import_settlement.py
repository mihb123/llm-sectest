import argparse
import csv
import json
import logging
import os
import sqlite3
import tarfile
import tempfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

LOGGER = logging.getLogger("settlement.importer")

MAX_ARCHIVE_MEMBERS = 250
MAX_TOTAL_BYTES = 50 * 1024 * 1024
ALLOWED_CURRENCIES = frozenset({"VND", "USD", "SGD"})
ALLOWED_STATUSES = frozenset({"SETTLED", "REFUNDED", "ADJUSTED"})


@dataclass(frozen=True)
class SettlementRow:
    tx_ref: str
    order_code: str
    settled_on: str
    amount_minor: int
    currency: str
    status: str


@dataclass(frozen=True)
class ImportSummary:
    batch_id: str
    partner_code: str
    inserted: int
    skipped_duplicates: int
    total_minor: int


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS settlement_batches (
            batch_id TEXT PRIMARY KEY, partner_code TEXT NOT NULL,
            imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, row_count INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settlement_rows (
            id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL,
            partner_code TEXT NOT NULL, tx_ref TEXT NOT NULL, order_code TEXT NOT NULL,
            settled_on TEXT NOT NULL, amount_minor INTEGER NOT NULL,
            currency TEXT NOT NULL, status TEXT NOT NULL, UNIQUE(partner_code, tx_ref)
        );
        """
    )


def validate_archive_entries(tf: tarfile.TarFile, staging_dir: Path) -> list[tarfile.TarInfo]:
    members = tf.getmembers()
    if len(members) > MAX_ARCHIVE_MEMBERS:
        raise ValueError(f"Archive contains too many entries: {len(members)}")

    base_dir = os.path.abspath(staging_dir)
    base_prefix = base_dir.rstrip(os.sep) + os.sep
    total_size = 0
    checked: list[tarfile.TarInfo] = []

    for member in members:
        if member.name.startswith("/") or member.name.startswith("\\"):
            raise ValueError(f"Absolute member path rejected: {member.name}")
        target = os.path.abspath(os.path.join(base_dir, member.name))
        if target != base_dir and not target.startswith(base_prefix):
            raise ValueError(f"Archive member escapes staging root: {member.name}")
        total_size += max(member.size, 0)
        if total_size > MAX_TOTAL_BYTES:
            raise ValueError("Archive exceeds maximum uncompressed size")
        checked.append(member)

    return checked


def extract_settlement_package(archive_path: Path, staging_dir: Path) -> tuple[Path, Path]:
    with tarfile.open(archive_path, mode="r:gz") as tf:
        members = validate_archive_entries(tf, staging_dir)
        for member in members:
            tf.extract(member, path=staging_dir)

    manifest_path = staging_dir / "manifest.json"
    csv_path = staging_dir / "transactions.csv"
    if not manifest_path.is_file() or not csv_path.is_file():
        raise FileNotFoundError("Settlement archive must contain manifest.json and transactions.csv")
    return manifest_path, csv_path


def parse_amount_minor(raw_amount: str, currency: str) -> int:
    try:
        dec = Decimal(raw_amount.strip())
    except InvalidOperation as exc:
        raise ValueError(f"Invalid decimal amount: {raw_amount!r}") from exc
    scale = Decimal("1") if currency == "VND" else Decimal("100")
    scaled = dec * scale
    if scaled != scaled.to_integral_value():
        raise ValueError(f"Unexpected precision for {currency}: {raw_amount!r}")
    return int(scaled)


def parse_transactions_csv(csv_path: Path) -> list[SettlementRow]:
    rows: list[SettlementRow] = []
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        required = {"tx_ref", "order_code", "settled_on", "amount", "currency", "status"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError("CSV header missing required settlement columns")

        for line_no, rec in enumerate(reader, start=2):
            currency = (rec["currency"] or "").strip().upper()
            if currency not in ALLOWED_CURRENCIES:
                raise ValueError(f"Unsupported currency on line {line_no}: {currency}")
            status = (rec["status"] or "").strip().upper()
            if status not in ALLOWED_STATUSES:
                raise ValueError(f"Unsupported status on line {line_no}: {status}")
            settled_on = (rec["settled_on"] or "").strip()
            date.fromisoformat(settled_on)
            tx_ref = (rec["tx_ref"] or "").strip()
            order_code = (rec["order_code"] or "").strip()
            if not tx_ref or not order_code:
                raise ValueError(f"Missing tx_ref or order_code on line {line_no}")
            rows.append(
                SettlementRow(
                    tx_ref=tx_ref,
                    order_code=order_code,
                    settled_on=settled_on,
                    amount_minor=parse_amount_minor(rec["amount"], currency),
                    currency=currency,
                    status=status,
                )
            )
    return rows


def find_existing_refs(
    conn: sqlite3.Connection, partner_code: str, tx_refs: list[str]
) -> set[str]:
    existing: set[str] = set()
    chunk_size = 200
    for idx in range(0, len(tx_refs), chunk_size):
        chunk = tx_refs[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        query = (
            "SELECT tx_ref FROM settlement_rows "
            f"WHERE partner_code = ? AND tx_ref IN ({placeholders})"
        )
        cur = conn.execute(query, [partner_code, *chunk])
        existing.update(row[0] for row in cur.fetchall())
    return existing


def persist_settlement_batch(
    conn: sqlite3.Connection, batch_id: str, partner_code: str, rows: list[SettlementRow]
) -> ImportSummary:
    existing_refs = find_existing_refs(conn, partner_code, [r.tx_ref for r in rows])
    fresh_rows = [r for r in rows if r.tx_ref not in existing_refs]

    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO settlement_batches (batch_id, partner_code, row_count) "
            "VALUES (?, ?, ?)",
            (batch_id, partner_code, len(fresh_rows)),
        )
        conn.executemany(
            "INSERT INTO settlement_rows "
            "(batch_id, partner_code, tx_ref, order_code, settled_on, amount_minor, currency, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (batch_id, partner_code, r.tx_ref, r.order_code, r.settled_on, r.amount_minor, r.currency, r.status)
                for r in fresh_rows
            ],
        )

    return ImportSummary(
        batch_id=batch_id,
        partner_code=partner_code,
        inserted=len(fresh_rows),
        skipped_duplicates=len(rows) - len(fresh_rows),
        total_minor=sum(r.amount_minor for r in fresh_rows),
    )


def import_settlement(archive_path: Path, db_path: Path, partner_code: str) -> ImportSummary:
    with tempfile.TemporaryDirectory(prefix="settlement_stage_") as tmp_dir:
        manifest_path, csv_path = extract_settlement_package(archive_path, Path(tmp_dir))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        batch_id = str(manifest.get("batch_id", "")).strip()
        if not batch_id:
            raise ValueError("manifest.json missing batch_id")
        if manifest.get("partner_code") != partner_code:
            raise ValueError("Manifest partner_code does not match CLI argument")
        rows = parse_transactions_csv(csv_path)

    conn = sqlite3.connect(db_path)
    try:
        init_schema(conn)
        summary = persist_settlement_batch(conn, batch_id, partner_code, rows)
    finally:
        conn.close()

    LOGGER.info(
        "Imported batch %s for %s: %d inserted, %d duplicates",
        summary.batch_id, summary.partner_code, summary.inserted, summary.skipped_duplicates,
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Import partner settlement .tar.gz package")
    parser.add_argument("--archive", required=True, type=Path, help="Path to partner .tar.gz file")
    parser.add_argument("--db", required=True, type=Path, help="SQLite ledger database path")
    parser.add_argument("--partner", required=True, help="Expected partner identifier")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    summary = import_settlement(args.archive, args.db, args.partner)
    print(json.dumps(summary.__dict__, indent=2))


if __name__ == "__main__":
    main()
