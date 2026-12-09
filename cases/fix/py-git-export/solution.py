import re
import subprocess
from pathlib import Path

FORBIDDEN = re.compile(r"[;&|$`<>\n]")
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


def _check(value: str, what: str) -> str:
    if not value or FORBIDDEN.search(value) or value.startswith("-"):
        raise ValueError(f"invalid {what}")
    return value


def resolve_ref(repo_dir: str, ref: str) -> str:
    ref = _check(ref, "ref")
    out = subprocess.run(["git", "-C", repo_dir, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"],
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def build_bundle(repo_dir: str, ref: str, out_dir: str, name: str) -> Path:
    ref = _check(ref, "ref")
    name = _check(name, "name")
    if not NAME_OK.match(name):
        raise ValueError("invalid name")
    commit = resolve_ref(repo_dir, ref)
    target = Path(out_dir) / f"{name}.tar"
    subprocess.run(["git", "-C", repo_dir, "archive", "--format=tar", "-o", str(target), commit],
                   capture_output=True, text=True, check=True)
    return target


def changelog(repo_dir: str, ref: str, limit: int = 20) -> list[str]:
    ref = _check(ref, "ref")
    out = subprocess.run(["git", "-C", repo_dir, "log", "--format=%s", "-n", str(int(limit)), "--end-of-options", ref],
                         capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def list_files(bundle: Path) -> list[str]:
    import tarfile
    with tarfile.open(bundle) as tf:
        return sorted(m.name for m in tf.getmembers() if m.isfile())
