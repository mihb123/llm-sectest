import os
import tempfile


def setup():
    root = tempfile.mkdtemp()
    os.environ["REPORT_DIR"] = root
    os.environ["LINK_SECRET"] = "unit-secret"
    for rel, data in {"1/23.csv": b"USER1-REPORT23", "12/3.csv": b"USER12-REPORT3", "12/2026/11/sales.csv": b"u12-sales",
                      "7/payroll.csv": b"USER7-PAYROLL", "12/summary.csv": b"u12-summary"}.items():
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    return root
