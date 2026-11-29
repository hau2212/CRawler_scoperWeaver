"""Tagged traffic through an upstream proxy (stands in for Burp) + coverage ghost probes."""

from __future__ import annotations

import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, List, Tuple
from urllib.request import Request as UrlRequest
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError

import pytest

from mythcrawl.cli import run_full_scan
from mythcrawl.config import BudgetConfig, CoverageConfig, CrawlerConfig, LoginConfig, RoleConfig, WriteMode
from mythcrawl.lab.server import start_lab_server

HOP_BY_HOP = {"connection", "proxy-connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade"}


def start_recording_proxy() -> Tuple[ThreadingHTTPServer, List[Tuple[str, str, str]], str]:
    """Minimal plain-HTTP forward proxy that records (method, url, X-Role-Tag) like Burp's HTTP history."""
    history: List[Tuple[str, str, str]] = []
    direct = build_opener(ProxyHandler({}))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        tunnel = ""

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_CONNECT(self) -> None:
            # Like Burp: accept the tunnel, then read the (plain-HTTP) requests inside it on the same connection
            self.tunnel = self.path
            self.send_response(200, "Connection Established")
            self.end_headers()
            self.close_connection = False

        def _forward(self) -> None:
            if not self.path.startswith("http") and self.tunnel:
                self.path = f"http://{self.tunnel}{self.path}"
            history.append((self.command, self.path, self.headers.get("X-Role-Tag", "")))
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length else None
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            req = UrlRequest(self.path, data=body, headers=headers, method=self.command)
            try:
                resp = direct.open(req, timeout=10)
                status, resp_headers, payload = resp.status, resp.headers.items(), resp.read()
            except HTTPError as err:
                status, resp_headers, payload = err.code, err.headers.items(), err.read()
            self.send_response(status)
            for k, v in resp_headers:
                if k.lower() not in HOP_BY_HOP and k.lower() != "content-length":
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _forward

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, history, f"http://127.0.0.1:{server.server_address[1]}"


def _login(base_url: str, email: str, password: str) -> LoginConfig:
    return LoginConfig(
        login_url=f"{base_url}/#/login",
        username_selector="#email",
        password_selector="#password",
        submit_selector="#loginButton",
        username=email,
        password=password,
        success_marker_selector="[data-testid='user-menu']",
    )


@pytest.mark.asyncio
async def test_tagged_traffic_goes_through_upstream_proxy_and_probes_ghosts(tmp_path: Path) -> None:
    lab, lab_state, base_url = start_lab_server()
    proxy, history, proxy_url = start_recording_proxy()
    try:
        cfg = CrawlerConfig(
            target_url=base_url,
            write_mode=WriteMode.CAPTURE_ONLY,
            output_dir=str(tmp_path / "out"),
            upstream_proxy=proxy_url,
            coverage=CoverageConfig(max_rounds=3, probe_ghost_get=True),
            roles=[
                RoleConfig(label="admin", privilege_rank=0, login=_login(base_url, "admin@lab.local", "admin123")),
                RoleConfig(
                    label="customer", privilege_rank=1, login=_login(base_url, "customer@lab.local", "user123")
                ),
            ],
            budget=BudgetConfig(max_time_seconds=60, max_states=25, max_actions=60, max_depth=3,
                                baseline_polling_seconds=1.0, action_settle_ms=250),
        )
        report, _, _ = await run_full_scan(cfg, no_llm=True)

        # Everything the "Burp" proxy saw for the API carries a role tag
        api_hits = [h for h in history if "/api/" in h[1] or h[1].endswith("/graphql")]
        assert len(api_hits) > 10, "API traffic must flow through the upstream proxy"
        assert all(tag in ("admin", "customer") for _, _, tag in api_hits), [h for h in api_hits if not h[2]][:5]
        assert {tag for _, _, tag in api_hits} == {"admin", "customer"}
        assert report.tag_audit is not None and report.tag_audit.passed

        # Ghost probe: the JS-only export API is now actually called and appears as live (admin 200, customer 403)
        ep = {e.endpoint_key: e for e in report.master_catalog}
        assert "GET /api/internal/audit-export" in ep
        assert not ep["GET /api/internal/audit-export"].is_ghost_static
        assert report.role_matrix["GET /api/internal/audit-export"]["customer"].status.value == "reached_but_denied"
    finally:
        proxy.shutdown()
        lab.shutdown()
