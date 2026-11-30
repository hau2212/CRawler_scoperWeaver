"""MCP server (Streamable HTTP at /mcp) exposing CrawlSession to an agent such as ScopeWeaver.

Tool descriptions are written for the calling LLM: they state what each tool guarantees (tags, scope, held writes)
so the agent never tries to do those things itself.
"""

from __future__ import annotations

import functools
import json
import os
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.routing import Route

from mythcrawl.serve.session import CrawlSession, SessionError

INSTRUCTIONS = (
    "MythCrawl = the hands for authenticated, multi-role API crawling. Each role has its own logged-in browser and "
    "egress port; MythCrawl stamps role/account tags and the session on every request and blocks out-of-scope hosts, "
    "so never add tags, cookies or tokens yourself and never send target traffic with other tools (Bash/curl/Burp send). "
    "Typical loop per role: start_session → crawl_sweep → get_gaps → resolve gaps with page_snapshot/navigate/click/"
    "fill_form/http_request → repeat get_gaps → get_report. Write requests (POST/PUT/PATCH/DELETE) are held; "
    "send one only through send_held_request, which requires human approval."
)


def _guard(fn: Callable[..., Awaitable[Dict[str, Any]]]):
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except SessionError as exc:
            return {"error": str(exc)}
    return wrapper


def build_mcp(session: CrawlSession) -> MCPServer:
    mcp = MCPServer(name="mythcrawl", instructions=INSTRUCTIONS)

    @mcp.tool(description="Start (or restart) a crawl session: opens one browser per role, logs each role in "
                          "(script / saved session / pasted token — credentials never pass through you), and opens "
                          "one tagged egress port per role. Target, scope hosts and roles come from the configuration "
                          "the user saved in the MythCrawl console (/ui): call it WITHOUT arguments unless the user "
                          "explicitly asks for another target or a subset of roles. The result lists target and "
                          "scope_hosts. extra_scope_hosts only adds hosts. If a compatible session is already "
                          "running (another worker started it) it is reused — pass restart=true only to start over.")
    @_guard
    async def start_session(target_url: Optional[str] = None, roles: Optional[List[str]] = None,
                            extra_scope_hosts: Optional[List[str]] = None, restart: bool = False) -> Dict[str, Any]:
        return await session.start(target_url, roles, extra_scope_hosts, restart)

    @mcp.tool(description="Test the configured logins NOW with a fresh login for every role (saved sessions are not "
                          "reused), through the real path role browser → role port → Burp → target. Returns per role: "
                          "authenticated, a precise failure reason (which field/selector, on-page error text, login "
                          "requests with status codes) and a screenshot link for the MythCrawl console. Restarts the "
                          "session — do not call it while other workers are crawling. Report the result verbatim.")
    @_guard
    async def test_login(roles: Optional[List[str]] = None) -> Dict[str, Any]:
        res = await session.start(None, roles, None, restart=True, fresh_login=True)
        for r in res.get("roles", []):
            if r.get("screenshot"):
                r["screenshot_url"] = f"http://localhost:8765/ui/api/shot/{r['screenshot']}"
        return res

    @mcp.tool(description="Session overview: target, roles, authentication, request counts, pending held writes.")
    @_guard
    async def session_status() -> Dict[str, Any]:
        return session.status()

    @mcp.tool(description="FIRST CALL after start_session. Runs everything deterministic for every role IN PARALLEL "
                          "in one call: static API map (JS call sites with real methods, source maps, OpenAPI), UI "
                          "sweep, then bulk verification — every GET endpoint of the map and of the other roles is "
                          "sent once per role through its own port, {id} filled with real ids from responses — and "
                          "classified reached / denied / absent. Returns per role counts, examples, and endpoints that "
                          "still need a real id. Afterwards only work on get_gaps(role). max_minutes = UI sweep "
                          "budget per role (default from config).")
    @_guard
    async def auto_crawl(roles: Optional[List[str]] = None, max_minutes: Optional[float] = None,
                         sweep: bool = True, verify: bool = True) -> Dict[str, Any]:
        return await session.auto_crawl(roles, max_minutes, sweep, verify)

    @mcp.tool(description="Deterministic full sweep of the UI for one role (menus, tabs, dropdowns, pagination, "
                          "forms with generated data, routes found in JS). Fast and cheap: always run it first for "
                          "every role, then use get_gaps. max_minutes limits this sweep.")
    @_guard
    async def crawl_sweep(role: str, max_minutes: Optional[float] = None) -> Dict[str, Any]:
        return await session.crawl_sweep(role, max_minutes)

    @mcp.tool(description="What the sweep could not do for this role: forms whose generated data did not pass "
                          "validation, ambiguous buttons it skipped, endpoints only seen in JS/OpenAPI (with the reason "
                          "they were not called), routes not opened, and pending held write requests. Work through "
                          "these with the browser tools / http_request.")
    @_guard
    async def get_gaps(role: str) -> Dict[str, Any]:
        return session.gaps(role)

    @mcp.tool(description="List interactive elements of the role's current page with ids (for click / fill_form), "
                          "including form fields (name, type, placeholder, pattern) and a risk flag.")
    @_guard
    async def page_snapshot(role: str) -> Dict[str, Any]:
        return await session.snapshot(role)

    @mcp.tool(description="Open an in-scope URL (absolute or path) in the role's browser. Returns requests it caused.")
    @_guard
    async def navigate(role: str, url: str) -> Dict[str, Any]:
        return await session.navigate(role, url)

    @mcp.tool(description="Click element `element_id` from the last page_snapshot. Logout is always blocked. Writes "
                          "it triggers are held (see new_held), not sent.")
    @_guard
    async def click(role: str, element_id: int) -> Dict[str, Any]:
        return await session.click(role, element_id)

    @mcp.tool(description="Fill the form behind submit element `element_id` with `values` (field name or label → "
                          "value; unspecified fields get generated data) and submit. Choose realistic values that "
                          "satisfy placeholders/patterns. The resulting write request is held, not sent.")
    @_guard
    async def fill_form(role: str, element_id: int, values: Dict[str, str]) -> Dict[str, Any]:
        return await session.fill_form(role, element_id, values)

    @mcp.tool(description="Send an HTTP request as `role` (its cookies + egress port; tags and session are added for "
                          "you). Use it to follow API chains (ids/links found in responses) and to try endpoints only "
                          "seen in JS. GET/HEAD/OPTIONS are sent; any other method is HELD and returns held_id.")
    @_guard
    async def http_request(role: str, method: str, url: str, headers: Optional[Dict[str, str]] = None,
                           body: str = "") -> Dict[str, Any]:
        return await session.http_request(role, method, url, headers, body)

    @mcp.tool(description="List held write requests (status: pending | sent | rejected | all).")
    @_guard
    async def list_held_requests(role: Optional[str] = None, status: str = "pending") -> Dict[str, Any]:
        return session.list_held(role, status)

    @mcp.tool(description="Actually send one held write request. REQUIRES HUMAN APPROVAL (ScopeWeaver interception "
                          "rule). Give a short reason: what API it reveals and why it is safe. Never call it for "
                          "delete/payment/password/account-deactivation actions unless the user explicitly asked.")
    @_guard
    async def send_held_request(held_id: str, reason: str) -> Dict[str, Any]:
        return await session.send_held(held_id, reason)

    @mcp.tool(description="Drop a held write request you decided not to send.")
    @_guard
    async def reject_held_request(held_id: str, reason: str = "") -> Dict[str, Any]:
        return session.reject_held(held_id, reason)

    @mcp.tool(description="Endpoint catalog so far (normalized METHOD /path/{id}) with per-role status codes; "
                          "'map_only' = seen in JS/OpenAPI but never called. Optional substring filter.")
    @_guard
    async def list_endpoints(role: Optional[str] = None, contains: str = "", limit: int = 100) -> Dict[str, Any]:
        return session.endpoints(role, contains, limit)

    @mcp.tool(description="Build the final report (Excel with APIs, role matrix, coverage, tag audit) and return "
                          "the summary. Call it when get_gaps has nothing actionable left for every role.")
    @_guard
    async def get_report() -> Dict[str, Any]:
        return await session.report()

    @mcp.tool(description="Close browsers and egress ports.")
    @_guard
    async def stop_session() -> Dict[str, Any]:
        return await session.stop()

    return mcp


class BearerAuth:
    """Tiny ASGI middleware: /mcp requires `Authorization: Bearer <token>` when a token is configured."""

    def __init__(self, app, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and self.token and scope.get("path", "").startswith("/mcp"):
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            if headers.get("authorization", "") != f"Bearer {self.token}":
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def build_app(session: CrawlSession, token: str, extra_routes: Optional[list] = None):
    mcp = build_mcp(session)
    app = mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        json_response=True,
    )

    async def health(_request):
        return JSONResponse({"status": "ok", "service": "mythcrawl", "session": session.status()})

    app.router.routes.append(Route("/health", health))
    for route in extra_routes or []:
        app.router.routes.append(route)
    return BearerAuth(app, token), mcp


def run_server(config_path: Path, host: str, port: int, token: str, workdir: Path, egress_bind: str,
               upstream: Optional[str], port_base: int, egress_enabled: bool = True) -> None:
    import uvicorn

    from mythcrawl.serve.console import ConsoleStore, build_console_routes

    # Config comes from the web console (<workdir>/console); first start seeds it from the mounted YAML
    store = ConsoleStore(workdir / "console", seed_config=config_path)
    config = store.load()
    egress = None
    if egress_enabled:
        from mythcrawl.serve.egress_runner import EgressRunner

        egress = EgressRunner(workdir / "egress", bind_host=egress_bind, upstream=upstream or None)
    session = CrawlSession(config, workdir, egress=egress, port_base=port_base)
    ui_password = os.environ.get("MYTHCRAWL_UI_PASSWORD") or os.environ.get("SCOPEWEAVER_ADMIN_PASSWORD", "")
    app, _ = build_app(session, token, build_console_routes(session, store, ui_password))
    uvicorn.run(app, host=host, port=port, log_level=os.environ.get("MYTHCRAWL_LOG_LEVEL", "warning"))


def tool_names() -> List[str]:
    """For docs/tests: the tool list exposed to the agent."""
    import asyncio

    from mythcrawl.config import CrawlerConfig, RoleConfig

    dummy = CrawlSession(CrawlerConfig(target_url="http://x.local", roles=[RoleConfig(label="a", privilege_rank=0)]),
                         Path("."))
    mcp = build_mcp(dummy)
    return [t.name for t in asyncio.run(mcp.list_tools())]


if __name__ == "__main__":  # pragma: no cover
    print(json.dumps(tool_names()))
