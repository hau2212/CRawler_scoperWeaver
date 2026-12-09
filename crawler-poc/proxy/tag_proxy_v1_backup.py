from mitmproxy import http

LAB_HOST = "127.0.0.1"
LAB_PORT = 5000

TAGS = {
    "X-Role-Tag": "admin",
    "X-Account-Tag": "admin01",
    "X-Crawl-Run-ID": "poc-001"
}


def request(flow: http.HTTPFlow):

    # Restrict the POC to the local test lab.
    if (
        flow.request.host != LAB_HOST
        or flow.request.port != LAB_PORT
    ):
        flow.response = http.Response.make(
            403,
            b"Outside local lab scope"
        )
        return

    # Enforce the configured test tags.
    for name, value in TAGS.items():
        flow.request.headers[name] = value

    print(
        f"[TAGGED] "
        f"{flow.request.method} "
        f"{flow.request.path}"
    )

    print("[TAG]", TAGS)
