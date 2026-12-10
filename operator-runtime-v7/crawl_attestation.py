"""Pure protocol helper: signs managed crawl requests (tag_proxy_v4.py)."""
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import urlsplit

HEADER = "X-Artex-Crawl-Proof"
# Keep equal to MaxBody in internal/crawlproof/proof.go.
MAX_BODY = 16 << 20
# Methods a proof may attribute. Whether a method may be SENT is decided by the
# project request policy (read_only: GET/HEAD + approved POST; lab_full: all).
PROOF_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")



def valid_canonical_origin(origin):
    if not isinstance(origin, str):
        return False

    if not origin.isascii() or len(origin) > 2048:
        return False

    if any(ord(c) <= 32 or ord(c) >= 127 for c in origin):
        return False

    try:
        u = urlsplit(origin)

        if u.scheme not in ("http", "https"):
            return False

        if (
            not u.hostname
            or u.username is not None
            or u.password is not None
            or u.path
            or u.query
            or u.fragment
            or "?" in origin
            or "#" in origin
        ):
            return False

        host = u.hostname

        if not re.fullmatch(r"[a-z0-9.-]+", host):
            return False

        if any(
            not label or label.startswith("-")
            or label.endswith("-")
            or len(label) > 63
            for label in host.split(".")
        ):
            return False

        port = u.port

        if port is not None and not 1 <= port <= 65535:
            return False

        default = 443 if u.scheme == "https" else 80

        canonical = f"{u.scheme}://{host}"

        if port is not None and port != default:
            canonical += f":{port}"

        return origin == canonical

    except (TypeError, ValueError):
        return False


def sign(key, session, method, origin, uri, body, *, timestamp=None, nonce=None):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("invalid crawl proof key")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session):
        raise ValueError("invalid crawl session")
    if not valid_canonical_origin(origin):
        raise ValueError("invalid canonical HTTP/HTTPS origin")
    if not (1 <= len(uri) <= 4096 and uri.startswith("/") and not uri.startswith("//") and "#" not in uri and all(33 <= ord(c) <= 126 for c in uri)):
        raise ValueError("invalid request URI")
    if not (
        method in PROOF_METHODS
        or (
            method == "CONNECT"
            and origin.startswith("https://")
            and uri == "/"
            and body == b""
        )
    ):
        raise ValueError("operation outside protocol scope")
    if not isinstance(body, bytes) or len(body) > MAX_BODY:
        raise ValueError("invalid request body")
    timestamp = int(time.time()) if timestamp is None else timestamp
    nonce = secrets.token_hex(16) if nonce is None else nonce
    if type(timestamp) is not int or not 0 < timestamp < 2**63 or not re.fullmatch(r"[0-9a-f]{32}", nonce):
        raise ValueError("invalid proof timestamp or nonce")
    message = "\n".join(("ARTEX-CRAWL-V1", session, str(timestamp), nonce, method, origin, uri, hashlib.sha256(body).hexdigest())).encode("ascii")
    mac = hmac.new(key, message, hashlib.sha256).hexdigest()
    return f"v1.{session}.{timestamp}.{nonce}.{mac}"
