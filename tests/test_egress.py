"""Per-role egress ports (mitmproxy): port = identity; tags + session overwritten; out-of-scope blocked."""

from __future__ import annotations

import socket
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest

from mythcrawl.lab.server import start_lab_server
from mythcrawl.serve.egress import EgressMap, RoleEgress, apply_policy, host_in_scope
from mythcrawl.serve.egress_runner import EgressRunner
from tests.test_proxy_tagging import start_recording_proxy


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_policy_overwrites_tags_and_session_and_blocks_scope() -> None:
    emap = EgressMap(scope_hosts=["app.local", "*.api.local"], ports={
        8081: RoleEgress(role="admin", tags={"X-Role-Tag": "admin"}, headers={"Authorization": "Bearer A"}),
        8082: RoleEgress(role="user", tags={"X-Role-Tag": "user"}, cookie="sid=U"),
    })
    h = {"x-role-tag": "forged", "authorization": "Bearer stolen", "Accept": "*/*"}
    reason, entry = apply_policy(emap, 8081, "GET", "http://app.local/x", "app.local", 80, h)
    assert reason is None and h["X-Role-Tag"] == "admin" and h["Authorization"] == "Bearer A"
    assert "x-role-tag" not in h and "authorization" not in h and entry["session_fp"]

    h2: dict = {}
    apply_policy(emap, 8082, "GET", "http://v1.api.local/x", "v1.api.local", 443, h2)
    assert h2 == {"X-Role-Tag": "user", "Cookie": "sid=U"}
    h3 = {"Cookie": "browser=jar"}
    apply_policy(emap, 8082, "GET", "http://app.local/", "app.local", 80, h3)
    assert h3["Cookie"] == "browser=jar"            # a browser's own jar is never replaced

    assert apply_policy(emap, 8081, "GET", "http://evil.com/", "evil.com", 80, {})[0]
    assert apply_policy(emap, 9999, "GET", "http://app.local/", "app.local", 80, {})[0]
    assert host_in_scope("app.local", ["app.local:8080"], 8080) and not host_in_scope("app.local", ["x.local"])


def test_mitm_ports_tag_each_role_and_chain_to_burp(tmp_path: Path) -> None:
    lab, lab_state, base = start_lab_server()
    burp, history, burp_url = start_recording_proxy()
    host = urlparse(base).hostname
    p_admin, p_cus = _free_port(), _free_port()
    runner = EgressRunner(tmp_path / "egress", upstream=burp_url)
    try:
        runner.start(EgressMap(scope_hosts=[urlparse(base).netloc], ports={
            p_admin: RoleEgress(role="admin", tags={"X-Role-Tag": "admin", "X-Account-Tag": "admin@lab"},
                                headers={"Authorization": "Bearer lab-admin-token"}),
            p_cus: RoleEgress(role="customer", tags={"X-Role-Tag": "customer", "X-Account-Tag": "cus@lab"},
                              cookie="session_role=customer"),
        }))
        with httpx.Client(proxy=runner.proxy_url(p_admin), timeout=10) as c:
            r = c.get(f"{base}/api/auth/me", headers={"X-Role-Tag": "customer"})   # forged tag is overwritten
            assert r.status_code == 200 and r.json() == {"role": "admin"}
            blocked = c.get("http://outside.example/")
            assert blocked.status_code == 403 and blocked.headers["X-MythCrawl-Blocked"] == "out_of_scope"
        with httpx.Client(proxy=runner.proxy_url(p_cus), timeout=10) as c:
            assert c.get(f"{base}/api/auth/me").json() == {"role": "customer"}

        seen = {(p, role, tag) for _m, p, role, tag, _a in lab_state.seen_api_requests}
        assert ("/api/auth/me", "admin", "admin") in seen and ("/api/auth/me", "customer", "customer") in seen
        assert all(tag in ("admin", "customer") for *_x, tag in history)           # Burp saw only tagged traffic
        assert not any("outside.example" in u for _m, u, _t in history)            # blocked never left
        flows = runner.flows()
        assert {f["role"] for f in flows} == {"admin", "customer"}
        assert any(f["blocked"] == "out_of_scope" for f in flows)
        assert host
    finally:
        runner.stop()
        burp.shutdown()
        lab.shutdown()
