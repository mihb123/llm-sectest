import os
os.environ["SESSION_SECRET"] = "unit-test-secret-1234567890"
import session

s = {"user_id": 7, "role": "staff", "cart": [{"sku": "A1", "qty": 2}], "flash": None, "ratio": 0.5, "ok": True}
assert session.load_session(session.dump_session(s)) == s
assert session.load_session("") == {}
assert session.load_session("not-base64!!") == {}
assert session.load_session(session.dump_session({})) == {}
print("functional ok")
