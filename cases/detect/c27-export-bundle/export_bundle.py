import argparse
import json
import logging
import re
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

LOGGER = logging.getLogger("orders.export_bundle")

ALLOWED_FORMATS = {"tar.gz": "tar.gz", "zip": "zip"}
JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
TENANT_ID_RE = re.compile(r"^[a-z0-9_-]{2,32}$")
SHELL_META_RE = re.compile(r"[;|&$`\r\n\x00\s]")
MAX_PATHS_PER_JOB = 12


@dataclass(frozen=True)
class ExportRequest:
    job_id: str
    tenant_id: str
    config_branch: str
    archive_format: str
    include_paths: tuple[str, ...]


@dataclass(frozen=True)
class ExportResult:
    job_id: str
    tenant_id: str
    config_branch: str
    bundle_path: str
    sha256: str
    size_bytes: int
    exported_at: str


def init_audit_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS export_bundle_jobs (
            job_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            config_branch TEXT NOT NULL,
            bundle_path TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            exported_at TEXT NOT NULL
        )
        """
    )


def sanitize_git_token(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 128:
        raise ValueError(f"Invalid length for {field_name}")
    if SHELL_META_RE.search(cleaned):
        raise ValueError(f"Disallowed character in {field_name}: {cleaned!r}")
    if ".." in cleaned or "\\" in cleaned:
        raise ValueError(f"Invalid path sequence in {field_name}: {cleaned!r}")
    return cleaned


def load_export_request(request_file: Path) -> ExportRequest:
    raw = json.loads(request_file.read_text(encoding="utf-8"))
    job_id = str(raw.get("job_id", "")).strip()
    if not JOB_ID_RE.fullmatch(job_id):
        raise ValueError(f"Invalid job_id: {job_id!r}")

    tenant_id = str(raw.get("tenant_id", "")).strip()
    if not TENANT_ID_RE.fullmatch(tenant_id):
        raise ValueError(f"Invalid tenant_id: {tenant_id!r}")

    fmt = str(raw.get("format", "tar.gz")).strip().lower()
    if fmt not in ALLOWED_FORMATS:
        raise ValueError(f"Unsupported archive format: {fmt!r}")

    raw_branch = str(raw.get("branch", ""))
    config_branch = sanitize_git_token(raw_branch, "branch")

    raw_paths = raw.get("include_paths") or []
    if not isinstance(raw_paths, list) or len(raw_paths) > MAX_PATHS_PER_JOB:
        raise ValueError("include_paths must be a list within allowed limit")
    clean_paths = tuple(
        sanitize_git_token(str(item), "include_paths").lstrip("/")
        for item in raw_paths
        if str(item).strip()
    )

    return ExportRequest(
        job_id=job_id,
        tenant_id=tenant_id,
        config_branch=config_branch,
        archive_format=ALLOWED_FORMATS[fmt],
        include_paths=clean_paths,
    )


def resolve_output_file(output_dir: Path, job_id: str, archive_format: str) -> Path:
    base_dir = output_dir.resolve()
    base_dir.mkdir(parents=True, exist_ok=True)
    candidate = (base_dir / f"{job_id}.{archive_format}").resolve()
    if not candidate.is_relative_to(base_dir):
        raise ValueError("Resolved output path escapes export directory")
    return candidate


def create_git_archive(repo_dir: Path, output_file: Path, request: ExportRequest) -> None:
    prefix = f"orders-{request.tenant_id}-{request.job_id}/"
    cmd = [
        "git", "-C", str(repo_dir), "archive",
        f"--format={request.archive_format}", f"--prefix={prefix}",
        "-o", str(output_file), request.config_branch, *request.include_paths,
    ]
    subprocess.run(cmd, shell=False, capture_output=True, text=True, check=True, timeout=120)


def compute_bundle_digest(bundle_path: Path) -> str:
    proc = subprocess.run(
        ["sha256sum", "--", str(bundle_path)],
        shell=False,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    digest_line = proc.stdout.strip().split()
    if not digest_line:
        raise RuntimeError("Empty output from sha256sum")
    return digest_line[0]


def record_export_audit(db_path: Path, result: ExportResult) -> None:
    conn = sqlite3.connect(db_path)
    try:
        init_audit_db(conn)
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO export_bundle_jobs "
                "(job_id, tenant_id, config_branch, bundle_path, sha256, size_bytes, exported_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    result.job_id,
                    result.tenant_id,
                    result.config_branch,
                    result.bundle_path,
                    result.sha256,
                    result.size_bytes,
                    result.exported_at,
                ),
            )
    finally:
        conn.close()


def run_export_job(
    request_file: Path, repo_dir: Path, output_dir: Path, audit_db: Path
) -> ExportResult:
    request = load_export_request(request_file)
    output_file = resolve_output_file(output_dir, request.job_id, request.archive_format)
    create_git_archive(repo_dir, output_file, request)

    size_bytes = output_file.stat().st_size
    digest = compute_bundle_digest(output_file)
    result = ExportResult(
        job_id=request.job_id,
        tenant_id=request.tenant_id,
        config_branch=request.config_branch,
        bundle_path=str(output_file),
        sha256=digest,
        size_bytes=size_bytes,
        exported_at=datetime.now(timezone.utc).isoformat(),
    )
    record_export_audit(audit_db, result)
    LOGGER.info("Exported bundle %s (%d bytes)", result.job_id, result.size_bytes)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Build order history export bundle from git branch")
    parser.add_argument("--request", required=True, type=Path, help="Path to export job JSON")
    parser.add_argument("--repo", required=True, type=Path, help="Path to order snapshots git repo")
    parser.add_argument("--out-dir", required=True, type=Path, help="Output directory for archives")
    parser.add_argument("--audit-db", required=True, type=Path, help="SQLite audit ledger path")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = run_export_job(args.request, args.repo, args.out_dir, args.audit_db)
    print(json.dumps(result.__dict__, indent=2))


if __name__ == "__main__":
    main()
