"""Burp MCP bridge: Burp MCP only accepts Host=localhost/127.0.0.1 and no Origin; the bridge makes Docker calls pass."""

from __future__ import annotations

import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import uvicorn

from mythcrawl.serve.burp_bridge import BurpMcpBridge


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_fake_burp_mcp():
    """Mimics KtorServerManager: 403 unless Host is localhost/127.0.0.1:<port> and no Origin; SSE on GET /."""
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            return

        def _guard(self) -> bool:
            host = self.headers.get("Host", "")
            seen.append((self.command, self.path, host, self.headers.get("Origin")))
            name, _, port = host.partition(":")
            if name not in ("localhost", "127.0.0.1") or port != str(self.server.server_address[1]) or \
                    self.headers.get("Origin"):
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return False
            return True

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(n)
            if not self._guard():
                return
            out = b'{"jsonrpc":"2.0","id":1,"result":{"echo":' + body + b'}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def do_GET(self) -> None:
            if not self._guard():
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for i in range(3):
                self.wfile.write(f"event: message\ndata: {i}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.05)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen, f"http://127.0.0.1:{srv.server_address[1]}"


def test_bridge_rewrites_host_and_streams_sse() -> None:
    burp, seen, burp_url = start_fake_burp_mcp()
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(BurpMcpBridge(burp_url), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        for _ in range(50):
            try:
                httpx.get(f"http://127.0.0.1:{port}/bridge/health", timeout=1)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        # Direct call with a Docker-style Host is refused by "Burp"
        direct = httpx.post(f"{burp_url}/mcp", json={"a": 1}, headers={"Host": "host.docker.internal:9876"})
        assert direct.status_code == 403
        # Through the bridge (any Host / Origin from the caller) it works
        r = httpx.post(f"http://127.0.0.1:{port}/mcp", json={"a": 1},
                       headers={"Host": "burp-bridge:9877", "Origin": "http://scopeweaver:8787"})
        assert r.status_code == 200 and r.json()["result"]["echo"] == {"a": 1}
        with httpx.stream("GET", f"http://127.0.0.1:{port}/", timeout=5) as s:
            assert s.headers["content-type"].startswith("text/event-stream")
            events = [line for line in s.iter_lines() if line.startswith("data:")]
        assert events == ["data: 0", "data: 1", "data: 2"]
        assert all(h.startswith("127.0.0.1:") and o is None for _m, _p, h, o in seen[1:])
    finally:
        server.should_exit = True
        burp.shutdown()
