
import os
from mitmproxy import http

LAB_HOST = "127.0.0.1"
LAB_PORT = 5000

TAGS = {
    "X-Project-ID": os.environ["PROJECT_ID"],
    "X-Target-ID": os.environ["TARGET_ID"],
    "X-Role-Tag": os.environ["ROLE_TAG"],
    "X-Account-Tag": os.environ["ACCOUNT_TAG"],
    "X-Crawl-Run-ID": os.environ["CRAWL_RUN_ID"],
}


def request(flow: http.HTTPFlow):

    # Restrict traffic to the authorized local lab.
    if (
        flow.request.scheme != "http"
        or flow.request.host != LAB_HOST
        or flow.request.port != LAB_PORT
    ):
        flow.response = http.Response.make(
            403,
            b"Outside authorized lab scope"
        )
        return

    # Only allow read-only operations and normal login/logout.
    path = flow.request.path.split("?", 1)[0]

    if not (
        flow.request.method == "GET"
        or (
            flow.request.method == "POST"
            and path in ("/login", "/logout")
        )
    ):
        flow.response = http.Response.make(
            403,
            b"Operation not allowed in crawling mode"
        )
        return

    # Tag authorized lab traffic.
    for name, value in TAGS.items():
        flow.request.headers[name] = value

    # Store session metadata internally.
    flow.metadata["crawl_tags"] = dict(TAGS)

    print(
        f"[TAGGED] {flow.request.method} {path}"
    )
    print("[TAGS]", TAGS)
