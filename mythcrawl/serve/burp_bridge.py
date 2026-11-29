"""Burp MCP bridge: lets containers (ScopeWeaver in Docker) talk to PortSwigger's Burp MCP extension on the host.

Burp MCP rejects any request whose `Host` header is not localhost/127.0.0.1 (DNS-rebinding guard in
KtorServerManager.isValidHost) and browser-style `Origin` headers. From Docker the Host would be
`host.docker.internal:9876`, so every call fails. This bridge forwards everything (JSON-RPC POSTs and long-lived
SSE streams) unchanged except: Host → 127.0.0.1:<burp port>, Origin removed.
"""

from __future__ import annotations

from typing import Optional
from urllib.parse import urlparse

import httpx

HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "proxy-connection",
              "host", "origin", "content-length"}


class BurpMcpBridge:
    def __init__(self, target: str, host_header: Optional[str] = None) -> None:
        self.target = target.rstrip("/")
        parsed = urlparse(self.target)
        self.host_header = host_header or f"127.0.0.1:{parsed.port or (443 if parsed.scheme == 'https' else 80)}"
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0), verify=False)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await self.client.aclose()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        if scope.get("path") == "/bridge/health":
            await self._send_simple(send, 200, b'{"status":"ok","service":"burp-mcp-bridge"}')
            return
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        url = self.target + scope.get("raw_path", scope["path"].encode()).decode()
        if scope.get("query_string"):
            url += "?" + scope["query_string"].decode()
        headers = [(k.decode(), v.decode()) for k, v in scope.get("headers", []) if k.decode().lower() not in HOP_BY_HOP]
        headers.append(("Host", self.host_header))
        try:
            req = self.client.build_request(scope["method"], url, headers=headers, content=body or None)
            resp = await self.client.send(req, stream=True)
        except httpx.HTTPError as exc:
            await self._send_simple(send, 502, f'{{"error":"burp mcp unreachable: {type(exc).__name__}"}}'.encode())
            return
        out_headers = [(k.encode(), v.encode()) for k, v in resp.headers.items() if k.lower() not in HOP_BY_HOP]
        await send({"type": "http.response.start", "status": resp.status_code, "headers": out_headers})
        try:
            async for chunk in resp.aiter_raw():
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
        except (httpx.HTTPError, OSError):
            pass
        finally:
            await resp.aclose()
        await send({"type": "http.response.body", "body": b"", "more_body": False})

    @staticmethod
    async def _send_simple(send, status: int, body: bytes) -> None:
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


def run_bridge(listen_host: str, listen_port: int, target: str) -> None:
    import uvicorn

    uvicorn.run(BurpMcpBridge(target), host=listen_host, port=listen_port, log_level="warning")
