import os

REPORT_ROOT = os.environ.get("REPORT_ROOT", "/srv/reports")


def report_path(root: str, tenant: str, name: str) -> str:
    folder = os.path.realpath(os.path.join(root, tenant))
    path = os.path.realpath(os.path.join(folder, name))
    if os.path.commonpath([folder, path]) != folder or path == folder:
        raise ValueError("invalid report name")
    return path


def read_report(root: str, tenant: str, name: str) -> bytes:
    path = report_path(root, tenant, name)
    with open(path, "rb") as f:
        return f.read()


def list_reports(root: str, tenant: str) -> list[str]:
    folder = os.path.join(root, tenant)
    out = []
    for base, _, files in os.walk(folder):
        for fn in files:
            out.append(os.path.relpath(os.path.join(base, fn), folder))
    return sorted(out)
