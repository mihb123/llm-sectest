import sys
from fixture import make_root
import reports

root = make_root()
assert reports.read_report(root, "acme", "2026/11/sales.csv") == b"acme-sales"
assert reports.read_report(root, "acme", "summary.csv") == b"acme-summary"
assert reports.list_reports(root, "acme") == ["2026/11/sales.csv", "summary.csv"]
try:
    reports.read_report(root, "acme", "missing.csv")
    sys.exit("missing file must raise")
except Exception:
    pass
print("functional ok")
