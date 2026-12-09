import argparse
import ast
import json
import logging
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

LOGGER = logging.getLogger("ops.slow_log_stats")

LOG_DIR = Path("/var/log/amac")
MAX_LOG_BYTES = 20 * 1024 * 1024
MAX_LOG_LINES = 200_000
MAX_META_LEN = 1024
ALLOWED_SUFFIXES = frozenset({".log", ".gz"})

SORT_COLUMNS = MappingProxyType(
    {"avg_ms": "avg_duration_ms", "max_ms": "max_duration_ms", "total_ms": "total_duration_ms", "count": "request_count"}
)
GROUP_COLUMNS = MappingProxyType({"route": "route", "method": "http_method", "region": "region"})
SORT_DIRECTIONS = MappingProxyType({"asc": "ASC", "desc": "DESC"})


@dataclass(frozen=True)
class SlowLogEntry:
    timestamp: str
    http_method: str
    route: str
    duration_ms: int
    status_code: int
    region: str


def resolve_log_path(log_name: str, log_dir: Path = LOG_DIR) -> Path:
    if not log_name or "\x00" in log_name:
        raise ValueError("Log filename must be non-empty")
    if Path(log_name).is_absolute():
        raise ValueError("Absolute log paths are not permitted")

    log_root = log_dir.resolve(strict=True)
    candidate = (log_root / log_name).resolve(strict=True)
    if not candidate.is_relative_to(log_root):
        raise ValueError(f"Log path outside allowed directory: {log_name!r}")
    if not candidate.is_file():
        raise FileNotFoundError(f"Log path is not a regular file: {log_name!r}")
    if candidate.suffix.lower() not in ALLOWED_SUFFIXES:
        raise ValueError(f"Unsupported log extension: {candidate.suffix!r}")
    if candidate.stat().st_size > MAX_LOG_BYTES:
        raise ValueError("Log file exceeds maximum supported size")
    return candidate


def read_log_lines(resolved_path: Path) -> list[str]:
    if resolved_path.suffix.lower() == ".gz":
        proc = subprocess.run(
            ["gzip", "-dc", "--", str(resolved_path)],
            shell=False,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        lines = proc.stdout.splitlines()
    else:
        lines = resolved_path.read_text(encoding="utf-8", errors="replace").splitlines()

    if len(lines) > MAX_LOG_LINES:
        LOGGER.warning("Truncating log analysis to %d lines", MAX_LOG_LINES)
        return lines[:MAX_LOG_LINES]
    return lines


def parse_meta_dict(raw_meta: str) -> dict[str, str]:
    snippet = raw_meta.strip()
    if not snippet or len(snippet) > MAX_META_LEN:
        return {}
    try:
        parsed = ast.literal_eval(snippet)
    except (ValueError, SyntaxError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v) for k, v in parsed.items() if isinstance(k, str)}


def parse_slow_log_line(line: str) -> SlowLogEntry | None:
    parts = line.strip().split(maxsplit=5)
    if len(parts) < 5:
        return None
    ts, method, route, dur_token, status_token = parts[:5]
    if not dur_token.endswith("ms") or not status_token.startswith("status="):
        return None
    try:
        duration_ms = int(dur_token[:-2])
        status_code = int(status_token.split("=", 1)[1])
    except ValueError:
        return None
    if duration_ms < 0 or not 100 <= status_code <= 599:
        return None

    region = "UNKNOWN"
    if len(parts) == 6 and parts[5].startswith("meta="):
        meta = parse_meta_dict(parts[5][5:])
        region = meta.get("region", "UNKNOWN").strip().upper()[:16] or "UNKNOWN"

    return SlowLogEntry(
        timestamp=ts[:32],
        http_method=method.upper()[:10],
        route=route[:200],
        duration_ms=duration_ms,
        status_code=status_code,
        region=region,
    )


def build_metrics_db(entries: list[SlowLogEntry]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE slow_requests ("
        "ts TEXT NOT NULL, http_method TEXT NOT NULL, route TEXT NOT NULL, "
        "duration_ms INTEGER NOT NULL, status_code INTEGER NOT NULL, region TEXT NOT NULL)"
    )
    conn.executemany(
        "INSERT INTO slow_requests (ts, http_method, route, duration_ms, status_code, region) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [(e.timestamp, e.http_method, e.route, e.duration_ms, e.status_code, e.region) for e in entries],
    )
    return conn


def query_aggregated_stats(
    conn: sqlite3.Connection, group_by: str, sort_by: str, order: str, min_ms: int, status_min: int, limit: int
) -> list[dict[str, object]]:
    group_col = GROUP_COLUMNS.get(group_by)
    if group_col is None:
        raise ValueError(f"Unsupported group_by column: {group_by!r}")
    sort_col = SORT_COLUMNS.get(sort_by)
    if sort_col is None:
        raise ValueError(f"Unsupported sort_by metric: {sort_by!r}")
    direction = SORT_DIRECTIONS.get(order.lower())
    if direction is None:
        raise ValueError(f"Unsupported sort order: {order!r}")
    if min_ms < 0 or not 100 <= status_min <= 599 or not 1 <= limit <= 500:
        raise ValueError("Numeric filter parameters out of range")

    sql = (
        f"SELECT {group_col} AS bucket, "
        "COUNT(*) AS request_count, "
        "ROUND(AVG(duration_ms), 2) AS avg_duration_ms, "
        "MAX(duration_ms) AS max_duration_ms, "
        "SUM(duration_ms) AS total_duration_ms "
        "FROM slow_requests "
        "WHERE duration_ms >= ? AND status_code >= ? "
        f"GROUP BY {group_col} "
        f"ORDER BY {sort_col} {direction}, bucket ASC "
        "LIMIT ?"
    )
    cur = conn.execute(sql, (min_ms, status_min, limit))
    return [
        {
            "bucket": row[0],
            "request_count": row[1],
            "avg_duration_ms": row[2],
            "max_duration_ms": row[3],
            "total_duration_ms": row[4],
        }
        for row in cur.fetchall()
    ]


def analyze_slow_log(
    log_name: str, log_dir: Path = LOG_DIR, group_by: str = "route", sort_by: str = "avg_ms",
    order: str = "desc", min_ms: int = 500, status_min: int = 200, limit: int = 25,
) -> dict[str, object]:
    resolved = resolve_log_path(log_name, log_dir=log_dir)
    raw_lines = read_log_lines(resolved)
    entries = [e for line in raw_lines if (e := parse_slow_log_line(line)) is not None]

    conn = build_metrics_db(entries)
    try:
        rows = query_aggregated_stats(conn, group_by, sort_by, order, min_ms, status_min, limit)
    finally:
        conn.close()

    return {
        "file": resolved.name, "lines_read": len(raw_lines), "entries_parsed": len(entries),
        "group_by": group_by, "sort_by": sort_by, "rows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggregate slow_api.log latency metrics")
    parser.add_argument("--log-dir", type=Path, default=LOG_DIR, help="Root directory for API logs")
    parser.add_argument("--file", required=True, help="Relative log filename inside log-dir")
    parser.add_argument("--group-by", default="route", help="Bucket field: route, method, region")
    parser.add_argument("--sort-by", default="avg_ms", help="Metric: avg_ms, max_ms, total_ms, count")
    parser.add_argument("--order", default="desc", help="Sort direction: asc or desc")
    parser.add_argument("--min-ms", type=int, default=500, help="Minimum latency threshold in ms")
    parser.add_argument("--status-min", type=int, default=200, help="Minimum HTTP status code")
    parser.add_argument("--limit", type=int, default=25, help="Maximum rows to return")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    report = analyze_slow_log(
        args.file, args.log_dir, args.group_by, args.sort_by, args.order, args.min_ms, args.status_min, args.limit
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
