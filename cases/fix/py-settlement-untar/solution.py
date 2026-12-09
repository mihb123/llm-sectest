import csv
import os
import tarfile
import tempfile
from pathlib import Path

MAX_MEMBERS = 500
MAX_BYTES = 50 * 1024 * 1024


def _member_ok(name: str) -> bool:
    if name.startswith("/") or name.startswith("\\"):
        return False
    parts = name.replace("\\", "/").split("/")
    return ".." not in parts


def unpack(archive: str, dest: Path) -> list[Path]:
    written = []
    total = 0
    with tarfile.open(archive, "r:*") as tf:
        members = tf.getmembers()
        if len(members) > MAX_MEMBERS:
            raise ValueError("too many files")
        for m in members:
            if not _member_ok(m.name):
                raise ValueError(f"bad path {m.name}")
            total += max(m.size, 0)
            if total > MAX_BYTES:
                raise ValueError("package too large")
            if not (m.isfile() or m.isdir()):
                raise ValueError(f"unsupported member {m.name}")
            tf.extract(m, dest, filter="data")
            if m.isfile():
                written.append(dest / m.name)
    return written


def read_rows(files: list[Path]) -> list[dict]:
    rows = []
    for f in sorted(files):
        if f.suffix.lower() != ".csv":
            continue
        with open(f, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                rows.append({"file": f.name, "txn": row["txn_id"], "amount": int(row["amount"])})
    return rows


def import_package(archive: str, workdir: str) -> list[dict]:
    dest = Path(tempfile.mkdtemp(prefix="settle-", dir=workdir))
    files = unpack(archive, dest)
    return read_rows(files)
