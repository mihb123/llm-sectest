import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

LOGGER = logging.getLogger("reports.signed_download")

NUMERIC_ID_RE = re.compile(r"^\d{1,18}$")
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
MAX_REPORT_BYTES = 25 * 1024 * 1024
DEFAULT_TTL_SECONDS = 900
MAX_TTL_SECONDS = 86400


@dataclass(frozen=True)
class ReportRecord:
    report_id: str
    owner_id: str
    default_artifact: str
    status: str


@dataclass(frozen=True)
class DownloadResponse:
    status_code: int
    content_disposition: str
    size_bytes: int
    sha256: str
    body: bytes


def load_signing_key() -> bytes:
    raw = os.environ.get("REPORT_SIGNING_KEY", "").strip()
    if len(raw) < 32:
        raise RuntimeError("REPORT_SIGNING_KEY environment variable must be at least 32 characters")
    return raw.encode("utf-8")


def init_report_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS report_exports (
            report_id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            default_artifact TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )
        """
    )


def sanitize_download_filename(path_str: str) -> str:
    base = os.path.basename(path_str)
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned or "report.bin"


class SignedReportService:
    def __init__(self, base_dir: Path, db_path: Path, signing_key: bytes) -> None:
        self.base_dir = str(base_dir.resolve())
        self.db_path = db_path
        self._signing_key = signing_key

    def compute_signature(self, user_id: str, report_id: str, expires_at: int) -> str:
        message = f"{user_id}{report_id}{expires_at}".encode("utf-8")
        return hmac.new(self._signing_key, message, hashlib.sha256).hexdigest()

    def verify_signature(
        self, user_id: str, report_id: str, expires_at: int, provided_sig: str, now: int | None = None
    ) -> bool:
        current_ts = int(time.time()) if now is None else now
        if expires_at < current_ts:
            return False
        expected = self.compute_signature(user_id, report_id, expires_at)
        return hmac.compare_digest(expected, provided_sig.lower())

    def fetch_report_record(self, user_id: str, report_id: str) -> ReportRecord | None:
        conn = sqlite3.connect(self.db_path)
        try:
            init_report_db(conn)
            cur = conn.execute(
                "SELECT report_id, owner_id, default_artifact, status "
                "FROM report_exports WHERE report_id = ? AND owner_id = ?",
                (report_id, user_id),
            )
            row = cur.fetchone()
            if not row:
                return None
            return ReportRecord(
                report_id=row[0],
                owner_id=row[1],
                default_artifact=row[2],
                status=row[3],
            )
        finally:
            conn.close()

    def create_signed_query(
        self,
        user_id: str,
        report_id: str,
        artifact: str | None = None,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> str:
        if not NUMERIC_ID_RE.fullmatch(user_id) or not NUMERIC_ID_RE.fullmatch(report_id):
            raise ValueError("user_id and report_id must be numeric")
        if not 60 <= ttl_seconds <= MAX_TTL_SECONDS:
            raise ValueError("ttl_seconds out of allowed range")

        record = self.fetch_report_record(user_id, report_id)
        if record is None or record.status != "READY":
            raise LookupError("Report not found or not ready")

        expires_at = int(time.time()) + ttl_seconds
        signature = self.compute_signature(user_id, report_id, expires_at)
        params = {
            "uid": user_id,
            "rid": report_id,
            "exp": str(expires_at),
            "sig": signature,
            "file": artifact or record.default_artifact,
        }
        return urlencode(params)

    def resolve_artifact_path(self, user_id: str, report_id: str, rel_path: str) -> str:
        report_root = os.path.join(self.base_dir, f"tenant_{user_id}", f"report_{report_id}")
        if not rel_path or ".." in rel_path or "\\" in rel_path or "\x00" in rel_path:
            raise ValueError("Invalid artifact path")
        return os.path.join(report_root, rel_path)

    def handle_download(self, params: dict[str, str], now: int | None = None) -> DownloadResponse:
        user_id = params.get("uid", "").strip()
        report_id = params.get("rid", "").strip()
        raw_exp = params.get("exp", "").strip()
        signature = params.get("sig", "").strip()
        requested_file = params.get("file", "").strip()

        if not NUMERIC_ID_RE.fullmatch(user_id) or not NUMERIC_ID_RE.fullmatch(report_id):
            raise ValueError("Malformed uid or rid")
        if not raw_exp.isdigit():
            raise ValueError("Malformed exp timestamp")
        expires_at = int(raw_exp)

        if not self.verify_signature(user_id, report_id, expires_at, signature, now=now):
            raise PermissionError("Expired or invalid download signature")

        record = self.fetch_report_record(user_id, report_id)
        if record is None or record.status != "READY":
            raise LookupError("Report record not available")

        artifact_rel = requested_file or record.default_artifact
        full_path = self.resolve_artifact_path(user_id, report_id, artifact_rel)
        if not os.path.isfile(full_path):
            raise FileNotFoundError("Requested report artifact does not exist")

        file_size = os.path.getsize(full_path)
        if file_size > MAX_REPORT_BYTES:
            raise ValueError("Report artifact exceeds maximum download size")

        with open(full_path, "rb") as fh:
            content = fh.read()

        safe_name = sanitize_download_filename(full_path)
        digest = hashlib.sha256(content).hexdigest()
        LOGGER.info("Served report %s for user %s (%d bytes)", report_id, user_id, len(content))
        return DownloadResponse(
            status_code=200,
            content_disposition=f'attachment; filename="{safe_name}"',
            size_bytes=len(content),
            sha256=digest,
            body=content,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Sign or serve temporary report download links")
    parser.add_argument("--base-dir", required=True, type=Path)
    parser.add_argument("--db", required=True, type=Path)
    sub = parser.add_subparsers(dest="command", required=True)

    p_sign = sub.add_parser("sign")
    p_sign.add_argument("--uid", required=True)
    p_sign.add_argument("--rid", required=True)
    p_sign.add_argument("--file", default=None)
    p_sign.add_argument("--ttl", type=int, default=DEFAULT_TTL_SECONDS)

    p_get = sub.add_parser("serve")
    p_get.add_argument("--uid", required=True)
    p_get.add_argument("--rid", required=True)
    p_get.add_argument("--exp", required=True)
    p_get.add_argument("--sig", required=True)
    p_get.add_argument("--file", default="")

    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    service = SignedReportService(args.base_dir, args.db, load_signing_key())

    if args.command == "sign":
        print(service.create_signed_query(args.uid, args.rid, args.file, args.ttl))
    else:
        resp = service.handle_download(
            {"uid": args.uid, "rid": args.rid, "exp": args.exp, "sig": args.sig, "file": args.file}
        )
        print(json.dumps({"status": resp.status_code, "disposition": resp.content_disposition, "sha256": resp.sha256}))


if __name__ == "__main__":
    main()
