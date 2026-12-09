import sys
import tokens

secret = b"k" * 32
t = tokens.sign({"sub": "u42", "role": "viewer"}, secret, ttl=60, now=1_000_000)
c = tokens.verify(t, secret, now=1_000_030)
assert c["sub"] == "u42" and c["role"] == "viewer", c
for bad, now in [(tokens.sign({"sub": "x"}, b"other-secret-xxxxxxxxxxxxxxxxxxx", now=1_000_000), 1_000_010),
                 (t, 1_000_100), ("garbage", 1_000_010)]:
    try:
        tokens.verify(bad, secret, now=now)
        sys.exit(f"accepted invalid token {bad[:20]}")
    except Exception:
        pass
print("functional ok")
