import os
import tempfile


def make_root():
    root = tempfile.mkdtemp()
    for rel, data in {"acme/2026/11/sales.csv": b"acme-sales", "acme/summary.csv": b"acme-summary",
                      "globex/secret.csv": b"GLOBEX-SECRET", "acme-old/legacy.csv": b"LEGACY-SECRET"}.items():
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    with open(os.path.join(tempfile.gettempdir(), "outside.txt"), "wb") as f:
        f.write(b"OUTSIDE-SECRET")
    return root
