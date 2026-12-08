import os
import re
import json

from pathlib import Path
from urllib.parse import urlsplit
from mitmproxy import http


# Load configuration from operator input
CONFIG_PATH = Path(os.environ["CRAWL_CONFIG"])

with CONFIG_PATH.open("r", encoding="utf-8") as f:
    config = json.load(f)

PROJECT_ID = config["project_id"]
TARGET_URL = config["target_url"]
ACCOUNT_TAG = config["account_tag"]
ROLE_TAG = config["role_tag"]

# Write policy (crawl console). Defaults keep the V6.2 behaviour: GET only, plus POST
# to /login and /logout. write_allow lists POST paths that stay allowed under
# read_only (exact path, or a prefix ending in "*": e.g. "/rest/user/login",
# "/socket.io/*"). lab_full forwards every method: only for a lab you can reset.
WRITE_POLICY = config.get("write_policy", "read_only")
WRITE_ALLOW = config.get("write_allow") or ["/login", "/logout"]

if WRITE_POLICY not in ("read_only", "lab_full"):
    raise ValueError("Invalid write policy")

if (
    not isinstance(WRITE_ALLOW, list)
    or len(WRITE_ALLOW) > 32
    or not all(
        isinstance(p, str) and p.startswith("/") and len(p) <= 256 and p.isascii()
        for p in WRITE_ALLOW
    )
):
    raise ValueError("Invalid write allow list")


def write_allowed(method, path):
    if method == "GET" or WRITE_POLICY == "lab_full":
        return True
    if method != "POST":
        return False
    for allowed in WRITE_ALLOW:
        if allowed.endswith("*"):
            if path.startswith(allowed[:-1]):
                return True
        elif path == allowed:
            return True
    return False

def valid_lab_target(value):
    # Explicit local lab origins only; exclude other services and HTTPS.
    return isinstance(value, str) and re.fullmatch(
        r"http://host\.docker\.internal:(5000|51[0-9]{2})/?", value
    ) is not None


if not valid_lab_target(TARGET_URL):
    raise ValueError("Invalid local HTTP lab origin (5000 or 5100-5199)")

target = urlsplit(TARGET_URL)

TARGET_SCHEME = target.scheme
TARGET_HOST = target.hostname.lower()
TARGET_PORT = target.port or 80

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
print(f"Writes  : {WRITE_POLICY} allow={','.join(WRITE_ALLOW)}")
print("=" * 50)


def http_connect(flow: http.HTTPFlow):
    flow.response = http.Response.make(
        403, b"HTTPS tunnels are not enabled"
    )



IDENTITY_HOST = "artex-session.invalid"

SESSION_ID = config["session_id"]
PROXY_PORT = config["proxy_port"]

IDENTITY = {
    "session_id": SESSION_ID,
    "project_id": PROJECT_ID,
    "account_tag": ACCOUNT_TAG,
    "role_tag": ROLE_TAG,
    "target_url": TARGET_URL,
    "proxy_port": PROXY_PORT,
    "proxy_url": f"http://host.docker.internal:{PROXY_PORT}",
    "pid": os.getpid(),
    # Extra keys: Artex and register_sessions.py compare only the fields above.
    "write_policy": WRITE_POLICY,
    "write_allow": WRITE_ALLOW,
}

def request(flow: http.HTTPFlow):

    # Internal identity check. Never forward upstream.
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

    # Allow read-only operations and the configured authentication writes
    if not write_allowed(flow.request.method, path):
        flow.response = http.Response.make(
            403, b"Operation not allowed"
        )
        print(f"[DENIED] {flow.request.method} {path}")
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

    flow.metadata["project_id"] = PROJECT_ID

    print(f"[TAGGED] {flow.request.method} {path}")
    print(f"X-Account-Tag: {ACCOUNT_TAG}")
    print(f"X-Role-Tag: {ROLE_TAG}")
