import os
import json
import sys

from pathlib import Path
from urllib.parse import urlsplit
from mitmproxy import http


# Load configuration from operator input
CONFIG_PATH = Path(os.environ["CRAWL_CONFIG"])
# Source-only opt-in: enable only with the matching native verifier deployed.
PROOF_ENABLED = os.environ.get("ARTEX_CRAWL_PROOF_ENABLED") == "1"
AUTH_ENABLED = os.environ.get("ARTEX_CRAWL_PROXY_AUTH_ENABLED") == "1"
if AUTH_ENABLED and not PROOF_ENABLED:
    raise ValueError("Proxy auth requires crawl proof")
if PROOF_ENABLED:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "manager"))
    from crawl_attestation import HEADER, sign
    from crawl_key_store import read_key
    from crawl_proxy_auth import expected_basic, consume_proxy_auth

with CONFIG_PATH.open("r", encoding="utf-8") as f:
    config = json.load(f)

sys.path.insert(
    0,
    str(Path(__file__).resolve().parent.parent / "manager")
)

from target_validation import valid_dynamic_target
from project_policy import validate_project_target
from request_policy import request_allowed

PROJECT_ID = config["project_id"]
TARGET_URL = config["target_url"]
ACCOUNT_TAG = config["account_tag"]
ROLE_TAG = config["role_tag"]

if not valid_dynamic_target(TARGET_URL):
    raise ValueError("Invalid canonical HTTP/HTTPS target")

APPROVED_POLICY = validate_project_target(
    PROJECT_ID,
    TARGET_URL,
)

# read_only (default) or lab_full. The scope checker returns lab_full only when
# ARTEX_CRAWL_LAB_WRITES=1 in the operator environment; check it here as well.
WRITE_POLICY = APPROVED_POLICY.get("write_policy") or "read_only"
if WRITE_POLICY not in ("read_only", "lab_full"):
    raise ValueError("Unknown project write policy")
if WRITE_POLICY == "lab_full" and os.environ.get("ARTEX_CRAWL_LAB_WRITES") != "1":
    raise ValueError("lab_full write policy requires ARTEX_CRAWL_LAB_WRITES=1")

target = urlsplit(TARGET_URL)

TARGET_SCHEME = target.scheme
TARGET_HOST = target.hostname.lower()
TARGET_PORT = target.port or (443 if TARGET_SCHEME == "https" else 80)

for value in (ACCOUNT_TAG, ROLE_TAG):
    if not value or not value.isascii() or any(
        ord(c) < 33 or ord(c) > 126 for c in value
    ):
        raise ValueError("Invalid tag value")


print("=" * 50)
print("Dynamic Request Tagging Proxy V4")
print(f"Project : {PROJECT_ID}")
print(f"Target  : {TARGET_URL}")
print(f"Account : {ACCOUNT_TAG}")
print(f"Role    : {ROLE_TAG}")
print(f"Writes  : {WRITE_POLICY}")
print("=" * 50)


import weakref

MAX_REQUEST_BODY = 16 << 20  # crawl_attestation.MAX_BODY / crawlproof.MaxBody

HTTPS_ENABLED = os.environ.get(
    "ARTEX_CRAWL_HTTPS_ENABLED"
) == "1"

AUTHENTICATED_CLIENTS = weakref.WeakKeyDictionary()

CONNECT_HEADER = "X-Artex-Crawl-Connect-Proof"


def approved_https_authority(flow):
    return (
        TARGET_SCHEME == "https"
        and flow.request.host.lower() == TARGET_HOST
        and flow.request.port == TARGET_PORT
    )


def http_connect(flow: http.HTTPFlow):
    flow.request.headers.pop(CONNECT_HEADER, None)
    flow.request.headers.pop("X-Artex-Crawl-Proof", None)
    flow.request.headers.pop("X-ARTEX-Replay-Nonce", None)

    AUTHENTICATED_CLIENTS.pop(flow.client_conn, None)

    if not HTTPS_ENABLED or not PROOF_ENABLED or not AUTH_ENABLED:
        flow.response = http.Response.make(
            403, b"Managed HTTPS disabled"
        )
        return

    if not consume_proxy_auth(
        flow.request.headers, EXPECTED_AUTH
    ):
        flow.response = http.Response.make(
            407,
            b"Proxy authentication required",
            {
                "Proxy-Authenticate":
                    'Basic realm="ARTEX managed crawl"'
            }
        )
        return

    if not approved_https_authority(flow):
        flow.response = http.Response.make(
            403, b"CONNECT outside approved scope"
        )
        return

    AUTHENTICATED_CLIENTS[flow.client_conn] = TARGET_URL




IDENTITY_HOST = "artex-session.invalid"

SESSION_ID = config["session_id"]
PROXY_PORT = config["proxy_port"]
PROOF_KEY = read_key(CONFIG_PATH.parent, SESSION_ID) if PROOF_ENABLED else None
EXPECTED_AUTH = expected_basic(PROOF_KEY, SESSION_ID) if AUTH_ENABLED else None

IDENTITY = {
    "session_id": SESSION_ID,
    "project_id": PROJECT_ID,
    "account_tag": ACCOUNT_TAG,
    "role_tag": ROLE_TAG,
    "target_url": TARGET_URL,
    "proxy_port": PROXY_PORT,
    "proxy_url": f"http://host.docker.internal:{PROXY_PORT}",
    "pid": os.getpid(),
    # Read by the api-recon skill (crawlstate.py managed); holds no secret.
    "write_policy": WRITE_POLICY,
    "allowed_methods": list(APPROVED_POLICY.get("allowed_methods") or []),
    "write_allow": list(APPROVED_POLICY.get("allowed_post_paths") or []),
}


def websocket_handshake_allowed(flow):
    """A WebSocket handshake is relayed only on the managed HTTPS path, where the
    ARTEX native proxy verifies it and go-mitmproxy relays the frames. Plain-HTTP
    WebSocket has no relay there; clients such as socket.io fall back to polling."""
    upgrade = flow.request.headers.get_all("Upgrade")
    return (
        len(upgrade) == 1
        and upgrade[0].lower() == "websocket"
        and flow.request.scheme == "https"
        and flow.request.method == "GET"
        and not flow.request.raw_content
    )


def normalize_body_framing(flow):
    """The native verifier requires an exact Content-Length (no chunked or
    streamed body). mitmproxy has already read the whole body, so re-frame it."""
    body = flow.request.raw_content or b""
    had_te = "transfer-encoding" in flow.request.headers
    flow.request.headers.pop("transfer-encoding", None)
    if body or had_te or "content-length" in flow.request.headers:
        flow.request.headers["content-length"] = str(len(body))


def http_connect_upstream(flow: http.HTTPFlow):
    flow.request.headers.pop(CONNECT_HEADER, None)
    flow.request.headers.pop("Proxy-Authorization", None)
    flow.request.headers.pop("X-Artex-Crawl-Proof", None)

    if (
        not HTTPS_ENABLED
        or not PROOF_ENABLED
        or not AUTH_ENABLED
        or not approved_https_authority(flow)
        or AUTHENTICATED_CLIENTS.get(flow.client_conn) != TARGET_URL
    ):
        flow.kill()
        return

    try:
        flow.request.headers[CONNECT_HEADER] = sign(
            PROOF_KEY,
            SESSION_ID,
            "CONNECT",
            TARGET_URL,
            "/",
            b"",
        )
    except (TypeError, ValueError):
        flow.kill()
        return


def request(flow: http.HTTPFlow):
    flow.request.headers.pop(CONNECT_HEADER, None)

    # Never trust a client-supplied proof or replay bypass.
    flow.request.headers.pop("X-Artex-Crawl-Proof", None)
    flow.request.headers.pop("X-ARTEX-Replay-Nonce", None)
    # Consume client auth even when authentication is disabled.
    if PROOF_ENABLED:
        if flow.request.scheme == "https":
            flow.request.headers.pop("Proxy-Authorization", None)

            client_ok = (
                HTTPS_ENABLED
                and AUTH_ENABLED
                and AUTHENTICATED_CLIENTS.get(
                    flow.client_conn
                ) == TARGET_URL
            )
        else:
            client_ok = consume_proxy_auth(
                flow.request.headers, EXPECTED_AUTH
            )
    else:
        flow.request.headers.pop("Proxy-Authorization", None)
        client_ok = True
    # Internal identity check. Never forward upstream. Answered before proxy
    # authentication on purpose: ARTEX's liveness check and the operator's
    # registration read it without the credential. It holds no secret (tags,
    # target, port, pid, write policy) and the proxy listens on loopback only.
    if flow.request.host.lower() == IDENTITY_HOST:
        if (
            flow.request.scheme == "http"
            and flow.request.port == 80
            and flow.request.method == "GET"
            and flow.request.path == "/identity"
        ):
            flow.response = http.Response.make(
                200,
                json.dumps(IDENTITY).encode("utf-8"),
                {
                    "Content-Type": "application/json",
                    "Cache-Control": "no-store",
                },
            )
        else:
            flow.response = http.Response.make(
                403, b"Invalid identity request"
            )
        return


    if not client_ok:
        flow.response = http.Response.make(407, b"Proxy authentication required", {"Proxy-Authenticate": 'Basic realm="ARTEX managed crawl"', "Cache-Control": "no-store"})
        return

    # Validate authorized target
    if (
        flow.request.scheme != TARGET_SCHEME
        or flow.request.host.lower() != TARGET_HOST
        or flow.request.port != TARGET_PORT
    ):
        flow.response = http.Response.make(
            403, b"Outside authorized scope"
        )
        print("[BLOCKED] Outside authorized scope")
        return

    path = flow.request.path.split("?", 1)[0]


    # Enforce the operator-approved project request policy.
    if not request_allowed(
        APPROVED_POLICY,
        flow.request.method,
        flow.request.path,
    ):
        # Name the request so the operator knows which path to approve.
        detail = f"{flow.request.method} {path}"[:512]
        flow.response = http.Response.make(
            403,
            f"Request outside project policy: {detail}".encode("ascii", "replace"),
            {"Content-Type": "text/plain", "Cache-Control": "no-store"},
        )
        print(f"[BLOCKED-POLICY] {detail} (write_policy={WRITE_POLICY})")
        return

    if flow.request.headers.get("Upgrade") and not websocket_handshake_allowed(flow):
        flow.response = http.Response.make(
            403,
            b"Upgrade not supported by the managed crawl chain "
            b"(WebSocket works on HTTPS targets only)",
            {"Content-Type": "text/plain", "Cache-Control": "no-store"},
        )
        print(f"[BLOCKED-UPGRADE] {flow.request.scheme} {path}")
        return

    if len(flow.request.raw_content or b"") > MAX_REQUEST_BODY:
        flow.response = http.Response.make(
            413,
            b"Request body exceeds the managed crawl limit (16 MiB)",
            {"Content-Type": "text/plain", "Cache-Control": "no-store"},
        )
        print(f"[BLOCKED-SIZE] {flow.request.method} {path}")
        return

    normalize_body_framing(flow)

    # Legacy mode must retain the original operation restrictions.
    if not (PROOF_ENABLED and AUTH_ENABLED):
        if not (
            flow.request.method == "GET"
            or (
                flow.request.method == "POST"
                and path in ("/login", "/logout")
            )
        ):
            flow.response = http.Response.make(
                403, b"Legacy operation not allowed"
            )
            return

    # Remove legacy metadata headers
    for name in (
        "X-Project-ID",
        "X-Target-ID",
        "X-Crawl-Run-ID",
    ):
        flow.request.headers.pop(name, None)

    # Apply the two required request headers
    flow.request.headers["X-Account-Tag"] = ACCOUNT_TAG
    flow.request.headers["X-Role-Tag"] = ROLE_TAG

    if PROOF_ENABLED:
        try:
            if flow.request.trailers:
                raise ValueError("unsupported managed transport")
            body = flow.request.raw_content
            if body is None:
                raise ValueError("request body unavailable")
            flow.request.headers[HEADER] = sign(PROOF_KEY, SESSION_ID, flow.request.method, TARGET_URL.rstrip("/"), flow.request.path, body)
        except (TypeError, ValueError):
            flow.response = http.Response.make(403, b"Managed request rejected")
            return

    flow.metadata["project_id"] = PROJECT_ID

    print(f"[TAGGED] {flow.request.method} {path}")
    print(f"X-Account-Tag: {ACCOUNT_TAG}")
    print(f"X-Role-Tag: {ROLE_TAG}")
