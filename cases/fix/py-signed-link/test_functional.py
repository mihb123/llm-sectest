import sys
from fixture import setup
setup()
import signed_report as sr

now = 1_000_000
link = sr.make_link(12, "2026/11/sales.csv", now + 600)
assert sr.open_link(link, now=now) == b"u12-sales"
assert sr.open_link(sr.make_link(12, "summary.csv", now + 600), now=now) == b"u12-summary"
for bad in [dict(link, exp=str(now + 601)), dict(link, sig="0" * 64)]:
    try:
        sr.open_link(bad, now=now)
        sys.exit("tampered link accepted")
    except Exception:
        pass
try:
    sr.open_link(link, now=now + 601)
    sys.exit("expired link accepted")
except Exception:
    pass
print("functional ok")
