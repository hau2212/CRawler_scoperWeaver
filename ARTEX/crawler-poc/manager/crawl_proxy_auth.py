"""Derive a client credential without exposing the request proof key."""
import base64
import hashlib
import hmac
import re

USERNAME = "artex-crawl"
DOMAIN = b"ARTEX-CRAWL-PROXY-AUTH-V1\n"


def proxy_password(key, session_id):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("invalid proxy credential key")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
        raise ValueError("invalid proxy credential session")
    return hmac.new(key, DOMAIN + session_id.encode("ascii"), hashlib.sha256).hexdigest()


def expected_basic(key, session_id):
    raw = USERNAME + ":" + proxy_password(key, session_id)
    return base64.b64encode(raw.encode("ascii"))


def consume_proxy_auth(headers, expected):
    values = headers.get_all("Proxy-Authorization")
    headers.pop("Proxy-Authorization", None)  # never forward client credential
    if expected is None:
        return True
    if len(values) != 1:
        return False
    scheme, sep, value = values[0].partition(" ")
    return bool(sep and scheme.lower() == "basic" and
                hmac.compare_digest(value.encode("utf-8"), expected))
