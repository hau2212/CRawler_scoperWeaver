"""End-to-end: `mythcrawl serve` as a real subprocess, driven over MCP the way ScopeWeaver's agent would.

Agent loop exercised: start_session → crawl_sweep → get_gaps → (resolve the voucher form the sweep could not pass)
→ held write → send_held_request (the approval-gated call) → http_request API chain → get_report.
Traffic path: browser / agent request → role egress port (mitmproxy) → recording proxy standing in for Burp → lab.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import httpx2
import pytest
import yaml

from mythcrawl.lab.server import start_lab_server
from tests.test_proxy_tagging import start_recording_proxy

TOKEN = "test-mcp-token"


def _free_ports(n: int) -> int:
    """Base port with n consecutive free ports."""
    for base in range(18100, 19000, 10):
        ok = True
        for p in range(base, base + n):
            with socket.socket() as s:
                try:
                    s.bind(("127.0.0.1", p))
                except OSError:
                    ok = False
                    break
        if ok:
            return base
    raise RuntimeError("no free ports")


def _write_config(path: Path, base_url: str) -> None:
    path.write_text(yaml.safe_dump({
        "target_url": base_url,
        "scope_hosts": ["api.lab.invalid"],
        "budget": {"max_time_seconds": 40, "max_states": 20, "max_actions": 50, "max_depth": 3,
                   "baseline_polling_seconds": 1.0, "action_settle_ms": 250},
        "coverage": {"max_rounds": 2},
        "roles": [
            {"label": "admin", "privilege_rank": 0, "login": {
                "login_url": f"{base_url}/#/login", "username_selector": "#email", "password_selector": "#password",
                "submit_selector": "#loginButton", "username": "admin@lab.local", "password": "${LAB_ADMIN_PW}",
                "success_marker_selector": "[data-testid='user-menu']"}},
            {"label": "customer", "privilege_rank": 1, "account_ref": "cus@lab.local",
             "cookies": [{"name": "session_role", "value": "customer"}], "session_check_url": "/api/auth/me"},
        ],
    }), encoding="utf-8")


async def _call(session, name: str, **args):
    res = await session.call_tool(name, args)
    data = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if data is None:
        data = json.loads(res.content[0].text)
    return data.get("result", data) if isinstance(data, dict) and set(data) == {"result"} else data


@pytest.mark.asyncio
async def test_serve_over_mcp_agent_loop(tmp_path: Path) -> None:
    from mcp import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    lab, lab_state, base = start_lab_server()
    burp, burp_history, burp_url = start_recording_proxy()
    cfg_path = tmp_path / "config.yaml"
    _write_config(cfg_path, base)
    base_port = _free_ports(3)
    mcp_port, port_base = base_port, base_port + 1
    env = {**os.environ, "MYTHCRAWL_MCP_TOKEN": TOKEN, "LAB_ADMIN_PW": "admin123"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "mythcrawl", "serve", "-c", str(cfg_path), "--port", str(mcp_port),
         "--workdir", str(tmp_path / "work"), "--port-base", str(port_base), "--upstream", burp_url],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{mcp_port}"
    try:
        for _ in range(80):
            try:
                if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.25)
        else:
            raise AssertionError(proc.stdout.read().decode(errors="ignore")[-2000:])

        # No token -> refused
        assert httpx.post(f"{url}/mcp", json={}, timeout=5).status_code == 401

        client = create_mcp_http_client(headers={"Authorization": f"Bearer {TOKEN}"},
                                        timeout=httpx2.Timeout(180))
        async with streamable_http_client(f"{url}/mcp", http_client=client) as streams:
            async with ClientSession(streams[0], streams[1]) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                assert {"start_session", "crawl_sweep", "get_gaps", "send_held_request", "get_report"} <= names

                started = await _call(s, "start_session")
                by_role = {r["role"]: r for r in started["roles"]}
                assert by_role["admin"]["authenticated"], started
                assert by_role["customer"]["authenticated"], started          # cookie session, no login form
                assert by_role["customer"]["egress_port"] == port_base + 1
                tl = await _call(s, "test_login")                # fresh login through the MCP tool
                assert all(r["authenticated"] for r in tl["roles"]), tl
                again = await _call(s, "start_session")          # a second worker must not tear it down
                assert again["already_active"] is True and len(again["roles"]) == 2
                assert "api.lab.invalid" in again["scope_hosts"]
                # an agent echoing the configured target must not drop the scope saved in the console
                re = await _call(s, "start_session", target_url=base + "/", restart=True)
                assert "api.lab.invalid" in re["scope_hosts"] and all(r["authenticated"] for r in re["roles"]), re

                auto = await _call(s, "auto_crawl", max_minutes=0.7)   # every role, in parallel, + bulk verify
                by = {r["role"]: r for r in auto["roles"]}
                assert by["admin"]["sweep"]["live_endpoints"] >= 6, auto
                assert by["admin"]["verify"]["reached"] >= 1, auto
                # the customer was sent admin-only GETs and got denied: role matrix evidence without the agent
                assert any("/api/admin/users" in x for x in by["customer"]["denied_examples"]), auto
                assert auto["static_map_endpoints"] >= 10 and auto["timings"]["total_s"] < 120

                gaps = await _call(s, "get_gaps", role="admin")
                voucher_gap = next(g for g in gaps["flagged_by_algorithm"] if "Áp dụng mã" in g["element"])

                # --- the agent resolves the gap itself
                await _call(s, "navigate", role="admin", url=voucher_gap["page_url"])
                snap = await _call(s, "page_snapshot", role="admin")
                open_btn = next(e for e in snap["elements"] if e["label"] == "Mã giảm giá")
                await _call(s, "click", role="admin", element_id=open_btn["id"])
                snap = await _call(s, "page_snapshot", role="admin")
                submit = next(e for e in snap["elements"] if e.get("form_fields") and "Áp dụng" in e["label"])
                assert submit["form_fields"][0]["placeholder"] == "VD: SALE-2026"
                filled = await _call(s, "fill_form", role="admin", element_id=submit["id"],
                                     values={"voucher_code": "SALE-2026"})
                held = [h for h in filled["new_held"] if h["url"].endswith("/api/vouchers/apply")]
                assert held, filled                                   # write captured, NOT sent
                assert lab_state.vouchers_applied == []

                # --- approval-gated send (ScopeWeaver asks a human before this call runs)
                sent = await _call(s, "send_held_request", held_id=held[0]["held_id"], reason="reveal voucher API")
                assert sent["status"] == 200 and lab_state.vouchers_applied == [{"voucher_code": "SALE-2026"}]

                # --- API chain / authorization probing with direct requests
                denied = await _call(s, "http_request", role="customer", method="GET", url="/api/admin/users")
                assert denied["status"] == 403
                write = await _call(s, "http_request", role="customer", method="POST", url="/api/orders", body="{}")
                assert write["status"] == "held" and lab_state.orders == []
                out = await _call(s, "http_request", role="admin", method="GET", url="http://evil.example/x")
                assert "out of scope" in out["error"]

                eps = await _call(s, "list_endpoints", contains="vouchers")
                assert eps["count"] >= 1

                report = await _call(s, "get_report")
                assert report["tag_audit"]["passed"], report
                assert Path(report["excel"]).exists()
                assert report["held"]["sent"] == 1 and report["held"]["pending"] >= 1
                assert set(report["egress"]) >= {"admin", "customer"}
                await _call(s, "stop_session")

        # Server side: every authenticated API call carried the tag of the session that made it
        authed = [r for r in lab_state.seen_api_requests if r[2]]
        assert authed and all(r[3] == r[2] for r in authed)
        assert ("POST", "/api/vouchers/apply", "admin", "admin", "admin@lab.local") in lab_state.seen_api_requests
        # "Burp" saw the traffic, all tagged, nothing out of scope
        api = [h for h in burp_history if "/api/" in h[1]]
        assert api and all(tag in ("admin", "customer") for _m, _u, tag in api)
        assert not any("evil.example" in u for _m, u, _t in burp_history)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        burp.shutdown()
        lab.shutdown()
