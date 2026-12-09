import hashlib
import hmac
import os
import time

REPORT_DIR = os.environ.get("REPORT_DIR", "/srv/reports")
SECRET = os.environ.get("LINK_SECRET", "change-me").encode()


class LinkError(Exception):
    pass


def _sig(uid: str, report: str, exp: str) -> str:
    msg = "\x1f".join((uid, report, exp)).encode()
    return hmac.new(SECRET, msg, hashlib.sha256).hexdigest()


def make_link(user_id: int, report: str, expires: int) -> dict:
    uid, exp = str(int(user_id)), str(int(expires))
    return {"uid": uid, "r": report, "exp": exp, "sig": _sig(uid, report, exp)}


def open_link(params: dict, now: float | None = None) -> bytes:
    now = time.time() if now is None else now
    uid, report, exp, sig = (params.get(k, "") for k in ("uid", "r", "exp", "sig"))
    if not (uid and report and exp and sig):
        raise LinkError("missing parameter")
    if not hmac.compare_digest(_sig(uid, report, exp), sig):
        raise LinkError("bad signature")
    if int(exp) < now:
        raise LinkError("link expired")
    if not uid.isdigit():
        raise LinkError("bad user")
    base = os.path.realpath(os.path.join(REPORT_DIR, uid))
    path = os.path.realpath(os.path.join(base, report))
    if os.path.commonpath([base, path]) != base or not os.path.isfile(path):
        raise LinkError("not found")
    with open(path, "rb") as f:
        return f.read()
