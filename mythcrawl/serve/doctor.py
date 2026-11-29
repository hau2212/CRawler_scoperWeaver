"""`mythcrawl doctor`: check every hop of the bundle and explain failures in Vietnamese."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional
from urllib.parse import urlparse

import httpx


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    hint: str = ""


MCP_INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "mythcrawl-doctor", "version": "1"}}}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _safe(fn: Callable[[], Check], name: str) -> Check:
    try:
        return fn()
    except Exception as exc:  # each check reports, never crashes the whole doctor
        return Check(name, False, f"{type(exc).__name__}: {str(exc)[:160]}")


def check_config(path: Optional[Path]) -> Check:
    from mythcrawl.config import load_config

    if not path or not path.exists():
        return Check("Config", False, f"không thấy {path}", "Mount config.yaml vào /config hoặc đặt MYTHCRAWL_CONFIG")
    cfg = load_config(path)
    roles = ", ".join(f"{r.label}({r.auth_method()})" for r in cfg.ordered_roles())
    return Check("Config", True, f"{cfg.target_url} · role: {roles}")


def check_browser() -> Check:
    import asyncio
    import tempfile

    from mythcrawl.browser.driver import BrowserDriver
    from mythcrawl.config import CrawlerConfig, RoleConfig
    from mythcrawl.logging_utils import JsonlLogger

    async def _go() -> str:
        tmp = Path(tempfile.mkdtemp())
        cfg = CrawlerConfig(target_url="http://127.0.0.1", roles=[RoleConfig(label="probe", privilege_rank=0)],
                            output_dir=str(tmp))
        driver = BrowserDriver(cfg, JsonlLogger(tmp / "doctor.jsonl"))  # same launch + fallback as the crawler
        await driver.start()
        version = driver._browser.version if driver._browser else "?"
        await driver.close()
        return version

    return Check("Trình duyệt (Chromium)", True, asyncio.run(_go()),)


def check_mitm() -> Check:
    import importlib.metadata as md

    return Check("mitmproxy (cổng theo role)", True, md.version("mitmproxy"))


def check_burp_proxy(url: str) -> Check:
    # Burp answers http://burp/ itself: proves the request really reached Burp, not just an open port
    r = httpx.get("http://burp/", proxy=url, timeout=8)
    ok = r.status_code == 200 and "burp" in r.text.lower()
    return Check("Burp proxy", ok, f"{url} → HTTP {r.status_code}",
                 "" if ok else "Burp đã bật? Listener có nhận kết nối từ Docker (host.docker.internal)? Intercept tắt?")


def check_burp_mcp(url: str, via_bridge: bool) -> Check:
    p = urlparse(url)
    headers = dict(MCP_HEADERS)
    if not via_bridge:
        headers["Host"] = f"127.0.0.1:{p.port or 80}"
    r = httpx.post(url.rstrip("/") + "/mcp", json=MCP_INIT, headers=headers, timeout=8)
    ok = r.status_code == 200
    name = "Burp MCP (qua cầu nối)" if via_bridge else "Burp MCP (trực tiếp)"
    hint = "" if ok else ("Bật Burp MCP (tab MCP → Enabled). Từ Docker: Advanced options → host 0.0.0.0 nếu "
                          "host.docker.internal không tới được 127.0.0.1 của máy.")
    return Check(name, ok, f"{url} → HTTP {r.status_code}", hint)


def check_target(target: str, proxy: Optional[str]) -> Check:
    name = "Target qua Burp" if proxy else "Target (đi thẳng)"
    try:
        r = httpx.get(target, proxy=proxy, timeout=12, verify=False, follow_redirects=True)
    except httpx.HTTPError as exc:
        if proxy and isinstance(exc, httpx.TimeoutException):
            hint = ("Burp nhận request nhưng không trả lời: (1) Proxy → Intercept đang ON? tắt đi / Forward request "
                    "đang treo; (2) Windows không tới được host này → Burp Settings → Network → Connections → Hostname "
                    "resolution overrides (vd host.docker.internal → 127.0.0.1); (3) Burp có Upstream proxy chặn")
        elif proxy:
            hint = "Burp không tới được target (Burp có phân giải được tên host? target có mở cổng?)"
        else:
            hint = "Container không tới được target (DNS / mạng / cổng)"
        return Check(name, False, f"{target}: {type(exc).__name__}", hint)
    ok = r.status_code < 500
    return Check(name, ok, f"{target} → HTTP {r.status_code}",
                 "" if ok else ("Burp trả lỗi khi chuyển tiếp tới target — xem Burp Event log / Dashboard" if proxy
                                else "Target trả lỗi máy chủ"))


def check_http(name: str, url: str, hint: str) -> Check:
    r = httpx.get(url, timeout=8)
    return Check(name, r.status_code < 500, f"{url} → HTTP {r.status_code}", "" if r.status_code < 500 else hint)


def _target_from_config(path: Path) -> str:
    try:
        from mythcrawl.config import load_config

        return load_config(path, expand_env=False).target_url
    except Exception:
        return ""


def run_doctor() -> List[Check]:
    env = os.environ
    checks: List[Check] = []
    cfg = env.get("MYTHCRAWL_CONFIG")
    checks.append(_safe(lambda: check_config(Path(cfg) if cfg else Path("config.yaml")), "Config"))
    checks.append(_safe(check_browser, "Trình duyệt (Chromium)"))
    checks.append(_safe(check_mitm, "mitmproxy (cổng theo role)"))
    if env.get("MYTHCRAWL_UPSTREAM"):
        checks.append(_safe(lambda: check_burp_proxy(env["MYTHCRAWL_UPSTREAM"]), "Burp proxy"))
    target = _target_from_config(Path(cfg) if cfg else Path("config.yaml"))
    if target:
        checks.append(_safe(lambda: check_target(target, None), "Target (đi thẳng)"))
        if env.get("MYTHCRAWL_UPSTREAM"):
            checks.append(_safe(lambda: check_target(target, env["MYTHCRAWL_UPSTREAM"]), "Target qua Burp"))
    if env.get("BURP_MCP_URL"):
        checks.append(_safe(lambda: check_burp_mcp(env["BURP_MCP_URL"], via_bridge=False), "Burp MCP (trực tiếp)"))
    if env.get("BURP_BRIDGE_URL"):
        checks.append(_safe(lambda: check_burp_mcp(env["BURP_BRIDGE_URL"], via_bridge=True), "Burp MCP (qua cầu nối)"))
    if env.get("SCOPEWEAVER_URL"):
        checks.append(_safe(lambda: check_http("ScopeWeaver", env["SCOPEWEAVER_URL"].rstrip("/") + "/api/auth/status",
                                               "Container scopeweaver đã chạy chưa?"), "ScopeWeaver"))
    if env.get("MYTHCRAWL_MCP_URL"):
        checks.append(_safe(lambda: check_http("MythCrawl MCP", env["MYTHCRAWL_MCP_URL"].rstrip("/") + "/health",
                                               "Container mythcrawl đã chạy chưa?"), "MythCrawl MCP"))
    return checks
