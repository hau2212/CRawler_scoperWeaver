import os
from mitmproxy import http

LAB_HOST = "host.docker.internal"
LAB_PORT = 5000

ACCOUNT_TAG = os.environ["ACCOUNT_TAG"]
ROLE_TAG = os.environ["ROLE_TAG"]


def request(flow: http.HTTPFlow):

    if (
        flow.request.scheme != "http"
        or flow.request.host != LAB_HOST
        or flow.request.port != LAB_PORT
    ):
        flow.response = http.Response.make(
            403, b"Outside authorized scope"
        )
        return

    path = flow.request.path.split("?", 1)[0]

    if not (
        flow.request.method == "GET"
        or (
            flow.request.method == "POST"
            and path in ("/login", "/logout")
        )
    ):
        flow.response = http.Response.make(
            403, b"Operation not allowed"
        )
        return

    flow.request.headers["X-Account-Tag"] = ACCOUNT_TAG
    flow.request.headers["X-Role-Tag"] = ROLE_TAG

    print(f"[TAGGED] {flow.request.method} {path}")
    print(f"X-Account-Tag: {ACCOUNT_TAG}")
    print(f"X-Role-Tag: {ROLE_TAG}")
