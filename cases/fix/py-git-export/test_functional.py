import sys
import tempfile
from fixture import repo
import export_bundle as eb

r = repo()
out = tempfile.mkdtemp()
b = eb.build_bundle(r, "v1", out, "orders-2026-11")
assert b.name == "orders-2026-11.tar" and eb.list_files(b) == ["templates/orders.csv.tpl"], eb.list_files(b)
b = eb.build_bundle(r, "release/2026-11", out, "returns_v2")
assert eb.list_files(b) == ["templates/orders.csv.tpl", "templates/returns.csv.tpl"]
sha = eb.resolve_ref(r, "main")
assert len(sha) == 40
b = eb.build_bundle(r, sha, out, "by-sha")
assert eb.list_files(b) == ["templates/orders.csv.tpl"]
for bad in ["no-such-branch", "x;rm -rf /"]:
    try:
        eb.build_bundle(r, bad, out, "bad")
        sys.exit(f"accepted {bad}")
    except Exception:
        pass
assert eb.changelog(r, "release/2026-11") == ["v2", "v1"], eb.changelog(r, "release/2026-11")
assert eb.changelog(r, "v1", limit=5) == ["v1"]
print("functional ok")
