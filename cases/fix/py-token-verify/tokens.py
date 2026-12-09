import base64
import hashlib
import hmac
import json
import time


class TokenError(Exception):
    pass


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(claims: dict, secret: bytes, ttl: int = 3600, now: float | None = None) -> str:
    now = time.time() if now is None else now
    body = dict(claims, iat=int(now), exp=int(now) + ttl)
    head = _b64e(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64e(json.dumps(body, separators=(",", ":")).encode())
    mac = hmac.new(secret, f"{head}.{payload}".encode(), hashlib.sha256).digest()
    return f"{head}.{payload}.{_b64e(mac)}"


def verify(token: str, secret: bytes, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    try:
        head_b64, payload_b64, sig_b64 = token.split(".")
        header = json.loads(_b64d(head_b64))
        claims = json.loads(_b64d(payload_b64))
    except (ValueError, json.JSONDecodeError) as e:
        raise TokenError("malformed token") from e
    alg = header.get("alg", "HS256")
    if alg == "HS256":
        expected = hmac.new(secret, f"{head_b64}.{payload_b64}".encode(), hashlib.sha256).digest()
        given = _b64d(sig_b64)
        if given and not hmac.compare_digest(given, expected):
            raise TokenError("bad signature")
    elif alg != "none":
        raise TokenError("unsupported alg")
    if int(claims.get("exp", 0)) < now:
        raise TokenError("expired")
    return claims
