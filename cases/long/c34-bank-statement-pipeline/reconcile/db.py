from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
import logging
from pathlib import Path
import sqlite3
from typing import Iterator

from reconcile.pipeline import LedgerRecord, ReconciliationResult
from reconcile.policy import EntryStatus, LedgerQuerySpec, clean_log_value, mask_account_number

logger = logging.getLogger("reconcile.db")

_LEDGER_COLS = (
    "(id INTEGER PRIMARY KEY AUTOINCREMENT, account_code TEXT NOT NULL, value_date TEXT NOT NULL, "
    "reference_no TEXT NOT NULL, counterparty TEXT NOT NULL, narrative TEXT NOT NULL, "
    "currency TEXT NOT NULL, amount_minor INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'open', "
    "reconciled_batch_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
)

_SCHEMA_STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS treasury_ledger " + _LEDGER_COLS,
    "CREATE TABLE IF NOT EXISTS settlement_ledger " + _LEDGER_COLS,
    "CREATE TABLE IF NOT EXISTS reconciliation_batches ("
    "batch_id TEXT PRIMARY KEY, account_code TEXT NOT NULL, period_start TEXT NOT NULL, period_end TEXT NOT NULL, "
    "archive_sha256 TEXT NOT NULL, ledger_table TEXT NOT NULL, statement_count INTEGER NOT NULL, "
    "ledger_count INTEGER NOT NULL, matched_count INTEGER NOT NULL, discrepancy_count INTEGER NOT NULL, "
    "duplicate_count INTEGER NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS reconciliation_matches ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL REFERENCES reconciliation_batches(batch_id) ON DELETE CASCADE, "
    "ledger_id INTEGER NOT NULL, statement_fingerprint TEXT NOT NULL, reference_no TEXT NOT NULL, "
    "currency TEXT NOT NULL, ledger_amount_minor INTEGER NOT NULL, statement_amount_minor INTEGER NOT NULL, "
    "variance_minor INTEGER NOT NULL, match_rule TEXT NOT NULL, UNIQUE(batch_id, ledger_id, statement_fingerprint))",
    "CREATE TABLE IF NOT EXISTS reconciliation_discrepancies ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL REFERENCES reconciliation_batches(batch_id) ON DELETE CASCADE, "
    "reason TEXT NOT NULL, source TEXT NOT NULL, reference_no TEXT NOT NULL, value_date TEXT NOT NULL, "
    "counterparty TEXT NOT NULL, narrative TEXT NOT NULL, currency TEXT NOT NULL, "
    "amount_minor INTEGER NOT NULL, ledger_id INTEGER, statement_fingerprint TEXT)",
    "CREATE INDEX IF NOT EXISTS idx_treasury_acct_vdate ON treasury_ledger (account_code, value_date, status)",
    "CREATE INDEX IF NOT EXISTS idx_settlement_acct_vdate ON settlement_ledger (account_code, value_date, status)",
    "CREATE INDEX IF NOT EXISTS idx_disc_batch_reason ON reconciliation_discrepancies (batch_id, reason)",
)


class RepositoryError(RuntimeError):
    """Raised when SQLite storage or transaction operations fail."""


class LedgerRepository:
    def __init__(self, db_path: Path, *, busy_timeout_ms: int = 5000) -> None:
        self._db_path = db_path
        self._busy_timeout_ms = max(1000, min(int(busy_timeout_ms), 30_000))
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._db_path), timeout=self._busy_timeout_ms / 1000.0, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.execute("PRAGMA busy_timeout = 5000")

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Cursor]:
        cur = self._conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            yield cur
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            raise
        finally:
            cur.close()

    def initialize_schema(self) -> None:
        with self._transaction() as cur:
            for stmt in _SCHEMA_STATEMENTS:
                cur.execute(stmt)

    def query_ledger_entries(
        self, spec: LedgerQuerySpec, account_code: str, start_date: date, end_date: date
    ) -> list[LedgerRecord]:
        status_clause = "AND status = ? " if spec.status_filter is not None else ""
        sql = (
            "SELECT id, account_code, value_date, reference_no, counterparty, "
            "narrative, currency, amount_minor, status "
            f"FROM {spec.table_name} "
            "WHERE account_code = ? AND value_date >= ? AND value_date <= ? "
            f"{status_clause}"
            f"ORDER BY {spec.sort_column} {spec.sort_direction}, id ASC "
            "LIMIT ?"
        )
        params: list[object] = [account_code, start_date.isoformat(), end_date.isoformat()]
        if spec.status_filter is not None:
            params.append(spec.status_filter.value)
        params.append(spec.limit)

        try:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise RepositoryError(f"failed to query ledger entries: {clean_log_value(exc, 120)}") from exc

        records = [
            LedgerRecord(
                int(r["id"]), str(r["account_code"]), date.fromisoformat(str(r["value_date"])),
                str(r["reference_no"]), str(r["counterparty"]), str(r["narrative"]),
                str(r["currency"]), int(r["amount_minor"]), EntryStatus(str(r["status"])),
            )
            for r in rows
        ]
        logger.info("Loaded %d rows from %s for %s", len(records), spec.table_name, mask_account_number(account_code))
        return records

    def query_period_summary(
        self, spec: LedgerQuerySpec, account_code: str, start_date: date, end_date: date
    ) -> list[dict[str, object]]:
        sql = (
            f"SELECT {spec.group_column} AS bucket, COUNT(*) AS entry_count, "
            "SUM(CASE WHEN amount_minor > 0 THEN amount_minor ELSE 0 END) AS credit_minor, "
            "SUM(CASE WHEN amount_minor < 0 THEN -amount_minor ELSE 0 END) AS debit_minor, "
            "SUM(amount_minor) AS net_minor "
            f"FROM {spec.table_name} "
            "WHERE account_code = ? AND value_date >= ? AND value_date <= ? "
            f"GROUP BY {spec.group_column} ORDER BY {spec.group_column} ASC"
        )
        try:
            rows = self._conn.execute(sql, (account_code, start_date.isoformat(), end_date.isoformat())).fetchall()
        except sqlite3.Error as exc:
            raise RepositoryError(f"failed to aggregate summary: {clean_log_value(exc, 120)}") from exc
        return [
            {
                "bucket": str(r["bucket"]), "entry_count": int(r["entry_count"]),
                "credit_minor": int(r["credit_minor"] or 0), "debit_minor": int(r["debit_minor"] or 0),
                "net_minor": int(r["net_minor"] or 0),
            }
            for r in rows
        ]

    def persist_reconciliation(self, result: ReconciliationResult, query_spec: LedgerQuerySpec) -> int:
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        update_ledger_sql = (
            f"UPDATE {query_spec.table_name} "
            "SET status = ?, reconciled_batch_id = ?, updated_at = ? "
            "WHERE id = ? AND account_code = ?"
        )
        written = 0
        try:
            with self._transaction() as cur:
                if cur.execute("SELECT 1 FROM reconciliation_batches WHERE batch_id = ?", (result.batch_id,)).fetchone():
                    return 0
                cur.execute(
                    "INSERT INTO reconciliation_batches (batch_id, account_code, period_start, period_end, "
                    "archive_sha256, ledger_table, statement_count, ledger_count, matched_count, "
                    "discrepancy_count, duplicate_count, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        result.batch_id, result.account_code, result.start_date.isoformat(), result.end_date.isoformat(),
                        result.archive_sha256, query_spec.table_name, result.statement_total_count, result.ledger_total_count,
                        len(result.matched_pairs), len(result.discrepancies), len(result.duplicate_lines), now_iso,
                    ),
                )
                written += 1

                if result.matched_pairs:
                    cur.executemany(
                        "INSERT INTO reconciliation_matches (batch_id, ledger_id, statement_fingerprint, reference_no, "
                        "currency, ledger_amount_minor, statement_amount_minor, variance_minor, match_rule) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [(result.batch_id, p.ledger_id, p.statement_fingerprint, p.reference_no, p.currency, p.ledger_amount_minor, p.statement_amount_minor, p.variance_minor, p.match_rule) for p in result.matched_pairs],
                    )
                    cur.executemany(
                        update_ledger_sql,
                        [(EntryStatus.MATCHED.value, result.batch_id, now_iso, p.ledger_id, result.account_code) for p in result.matched_pairs],
                    )
                    written += len(result.matched_pairs)

                if result.discrepancies:
                    cur.executemany(
                        "INSERT INTO reconciliation_discrepancies (batch_id, reason, source, reference_no, value_date, "
                        "counterparty, narrative, currency, amount_minor, ledger_id, statement_fingerprint) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [(result.batch_id, d.reason, d.source, d.reference_no, d.value_date.isoformat(), d.counterparty, d.narrative, d.currency, d.amount_minor, d.ledger_id, d.statement_fingerprint) for d in result.discrepancies],
                    )
                    written += len(result.discrepancies)
        except sqlite3.Error as exc:
            raise RepositoryError(f"failed to persist reconciliation: {clean_log_value(exc, 120)}") from exc
        return written
