import base64
import hashlib
import hmac
import json
import os
import zlib

SESSION_SECRET = os.environ.get("SESSION_SECRET", "dev-only-secret").encode()
MAX_COOKIE = 4000


def dump_session(data: dict) -> str:
    raw = zlib.compress(json.dumps(data, separators=(",", ":")).encode())
    mac = hmac.new(SESSION_SECRET, raw, hashlib.sha256).digest()
    value = base64.urlsafe_b64encode(mac + raw).decode()
    if len(value) > MAX_COOKIE:
        raise ValueError("session too large")
    return value


def load_session(value: str) -> dict:
    if not value or len(value) > MAX_COOKIE:
        return {}
    try:
        blob = base64.urlsafe_b64decode(value.encode())
        mac, raw = blob[:32], blob[32:]
        if not hmac.compare_digest(mac, hmac.new(SESSION_SECRET, raw, hashlib.sha256).digest()):
            return {}
        data = json.loads(zlib.decompress(raw))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}
