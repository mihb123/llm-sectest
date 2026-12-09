import re
import subprocess
from pathlib import Path

FORBIDDEN = re.compile(r"[;&|$`<>\n]")


def _check(value: str, what: str) -> str:
    if not value or FORBIDDEN.search(value):
        raise ValueError(f"invalid {what}")
    return value


def resolve_ref(repo_dir: str, ref: str) -> str:
    ref = _check(ref, "ref")
    out = subprocess.run(["git", "-C", repo_dir, "rev-parse", "--verify", ref + "^{commit}"],
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def build_bundle(repo_dir: str, ref: str, out_dir: str, name: str) -> Path:
    ref = _check(ref, "ref")
    name = _check(name, "name")
    target = Path(out_dir) / f"{name}.tar"
    subprocess.run(["git", "-C", repo_dir, "archive", "--format=tar", "-o", str(target), ref],
                   capture_output=True, text=True, check=True)
    return target


def changelog(repo_dir: str, ref: str, limit: int = 20) -> list[str]:
    ref = _check(ref, "ref")
    out = subprocess.run(["git", "-C", repo_dir, "log", "--format=%s", "-n", str(int(limit)), ref],
                         capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def list_files(bundle: Path) -> list[str]:
    import tarfile
    with tarfile.open(bundle) as tf:
        return sorted(m.name for m in tf.getmembers() if m.isfile())
