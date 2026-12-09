import base64
import os
import pickle
import zlib

SESSION_SECRET = os.environ.get("SESSION_SECRET", "dev-only-secret").encode()
MAX_COOKIE = 4000


def dump_session(data: dict) -> str:
    raw = zlib.compress(pickle.dumps(data, protocol=pickle.HIGHEST_PROTOCOL))
    value = base64.urlsafe_b64encode(raw).decode()
    if len(value) > MAX_COOKIE:
        raise ValueError("session too large")
    return value


def load_session(value: str) -> dict:
    if not value or len(value) > MAX_COOKIE:
        return {}
    try:
        data = pickle.loads(zlib.decompress(base64.urlsafe_b64decode(value.encode())))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}
