"""Web config console: seed from YAML, masked secrets, keep-on-empty, validation, hot apply, real login test, UI."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
import yaml
from starlette.testclient import TestClient

from mythcrawl.lab.server import start_lab_server
from mythcrawl.serve.console import ConsoleStore, build_console_routes
from mythcrawl.serve.mcp_server import build_app
from mythcrawl.serve.session import CrawlSession

PW = "console-pass-123"


def _lab_yaml(path: Path, base: str) -> None:
    path.write_text(yaml.safe_dump({
        "target_url": base,
        "roles": [
            {"label": "admin", "privilege_rank": 0, "login": {
                "login_url": f"{base}/#/login", "username_selector": "#email", "password_selector": "#password",
                "submit_selector": "#loginButton", "username": "admin@lab.local", "password": "${LAB_PW}",
                "success_marker_selector": "[data-testid='user-menu']"}},
            {"label": "customer", "privilege_rank": 1, "account_ref": "cus@lab.local",
             "cookies": [{"name": "session_role", "value": "customer"}], "session_check_url": "/api/auth/me"},
        ],
    }), encoding="utf-8")


def _client(tmp_path: Path, base: str, monkeypatch) -> tuple[TestClient, CrawlSession, ConsoleStore]:
    monkeypatch.setenv("LAB_PW", "admin123")
    seed = tmp_path / "config.yaml"
    _lab_yaml(seed, base)
    store = ConsoleStore(tmp_path / "work" / "console", seed_config=seed)
    session = CrawlSession(store.load(), tmp_path / "work", egress=None)
    app, _ = build_app(session, "tok", build_console_routes(session, store, PW))
    return TestClient(app), session, store


def test_console_api_seed_secrets_validation_apply_and_login(tmp_path: Path, monkeypatch) -> None:
    lab, _state, base = start_lab_server()
    try:
        c, session, store = _client(tmp_path, base, monkeypatch)
        with c:
            assert c.get("/ui/api/config").status_code == 401
            assert c.post("/ui/api/login", json={"password": "nope"}).status_code == 403
            assert c.post("/ui/api/login", json={"password": PW}).status_code == 200

            cfg = c.get("/ui/api/config").json()
            raw = json.dumps(cfg)
            assert "admin123" not in raw and "customer" in raw                 # secrets never sent back
            admin, cus = cfg["form"]["roles"]
            assert admin["auth"] == "password" and admin["password"]["set"] and admin["username_selector"] == "#email"
            assert cus["auth"] == "cookie" and cus["cookies"][0] == {"name": "session_role", "ref": cus["cookies"][0]["ref"],
                                                                     "set": True}
            assert json.loads((store.dir / "secrets.json").read_text())[admin["password"]["ref"]] == "admin123"
            assert oct((store.dir / "secrets.json").stat().st_mode)[-3:] == "600"

            # Edit: add a scope host + a token role; admin password left EMPTY -> kept
            form = cfg["form"]
            form["scope_hosts"] = ["api.lab.local"]
            form["tagging"]["static_headers"] = {"X-Pentest-Team": "red"}
            form["roles"].append({"label": "staff", "auth": "token", "account_ref": "staff@lab",
                                  "headers": [{"name": "Authorization", "value": "Bearer lab-admin-token"}],
                                  "session_check_url": "/api/auth/me"})
            r = c.put("/ui/api/config", json=form)
            assert r.status_code == 200, r.text
            bc = session.base_config
            assert [x.label for x in bc.ordered_roles()] == ["admin", "customer", "staff"]
            assert bc.ordered_roles()[0].login.password == "admin123"                 # kept
            assert bc.ordered_roles()[2].extra_headers == {"Authorization": "Bearer lab-admin-token"}
            assert "api.lab.local" in bc.scope_hosts
            assert bc.tag_headers_for_role(bc.ordered_roles()[2])["X-Pentest-Team"] == "red"
            assert "lab-admin-token" not in r.text

            # Validation errors are explained, nothing is saved
            bad = dict(form, roles=[{"label": "x", "auth": "password", "username": "u"}])
            r = c.put("/ui/api/config", json=bad)
            assert r.status_code == 400 and "mật khẩu" in r.json()["error"]
            assert [x.label for x in session.base_config.ordered_roles()] == ["admin", "customer", "staff"]

            # Real login test through the session path
            res = c.post("/ui/api/test-login").json()
            by = {x["role"]: x for x in res["roles"]}
            assert all(by[k]["authenticated"] for k in ("admin", "customer", "staff")), res
            st = c.get("/ui/api/status").json()
            assert st["session"]["active"] and len(st["session"]["roles"]) == 3

            # Restart reads the saved console config, not the seed YAML
            store2 = ConsoleStore(store.dir, seed_config=tmp_path / "config.yaml")
            assert [x.label for x in store2.load().ordered_roles()] == ["admin", "customer", "staff"]
            c.post("/ui/api/test-login")  # leave a session to be closed by the next save
            assert "đã được đóng" in c.put("/ui/api/config", json=form).json()["warnings"][0]
    finally:
        lab.shutdown()


def test_unreachable_target_is_reported_per_role(tmp_path: Path, monkeypatch) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead = f"http://127.0.0.1:{s.getsockname()[1]}"
    c, _session, _store = _client(tmp_path, dead, monkeypatch)
    with c:
        c.post("/ui/api/login", json={"password": PW})
        res = c.post("/ui/api/test-login").json()
        for role in res["roles"]:
            assert not role["authenticated"] and "cannot reach" in role["message"], role


@pytest.mark.asyncio
async def test_console_ui_in_a_real_browser(tmp_path: Path, monkeypatch) -> None:
    from playwright.async_api import async_playwright

    lab, _state, base = start_lab_server()
    seed = tmp_path / "config.yaml"
    _lab_yaml(seed, base)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "LAB_PW": "admin123", "MYTHCRAWL_UI_PASSWORD": PW, "MYTHCRAWL_MCP_TOKEN": "tok"}
    proc = subprocess.Popen([sys.executable, "-m", "mythcrawl", "serve", "-c", str(seed), "--port", str(port),
                             "--workdir", str(tmp_path / "w"), "--no-egress"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(80):
            try:
                if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.25)
        async with async_playwright() as p:
            from mythcrawl.browser.driver import BrowserDriver  # noqa: F401  (same browser fallback as the crawler)
            try:
                browser = await p.chromium.launch()
            except Exception:
                browser = await p.chromium.launch(channel="chrome")
            page = await browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{url}/ui")
            await page.fill("#pw", PW)
            await page.click("#loginBox button.primary")
            try:
                await page.wait_for_selector("#app:not([hidden]) .role", timeout=15000)
            except Exception:
                raise AssertionError(f"login UI failed: errors={errors} msg={await page.inner_text('#loginErr')}")
            assert await page.input_value("#target_url") == base
            assert await page.locator(".role").count() == 2
            # add a scope host and a third role (token) through the UI, then save
            await page.click("text=+ Thêm host")
            await page.locator("#scope .row input").last.fill("api.lab.local")
            await page.click("text=+ Thêm role")
            card = page.locator(".role").nth(2)
            await card.locator(".label").fill("staff")
            await card.locator(".auth").select_option("token")
            await card.locator(".hdrs .row input").nth(1).fill("Bearer lab-admin-token")
            await page.click("#btnSave")
            await page.wait_for_function("document.getElementById('toast').textContent.includes('Đã lưu')")
            await page.click("#btnTest")
            await page.wait_for_selector("#testRes tr:nth-child(3)", timeout=60000)
            text = await page.inner_text("#testRes")
            assert text.count("✓") == 3, text
            assert not errors, errors
            await browser.close()
        saved = json.loads((tmp_path / "w" / "console" / "form.json").read_text())
        assert [r["label"] for r in saved["roles"]] == ["admin", "customer", "staff"]
        assert saved["scope_hosts"] == ["api.lab.local"]
        assert "lab-admin-token" not in json.dumps(saved)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        lab.shutdown()


def test_failed_login_explains_why(tmp_path: Path, monkeypatch) -> None:
    lab, _state, base = start_lab_server()
    try:
        c, session, store = _client(tmp_path, base, monkeypatch)
        with c:
            c.post("/ui/api/login", json={"password": PW})
            form = c.get("/ui/api/config").json()["form"]
            admin = form["roles"][0]
            admin["password"] = {"value": "wrong-password", "ref": admin["password"]["ref"]}
            form["roles"] = [admin, {**admin, "label": "badsel", "username_selector": "#nope",
                                     "password": {"value": "x"}}]
            assert c.put("/ui/api/config", json=form).status_code == 200
            for r in session.base_config.roles:
                r.login.wait_after_submit_ms = 2000
            res = {x["role"]: x for x in c.post("/ui/api/test-login").json()["roles"]}
            wrong = res["admin"]
            assert not wrong["authenticated"]
            assert "đã bấm đăng nhập" in wrong["message"] and "/api/auth/login → 401" in wrong["message"], wrong
            assert wrong["screenshot"].endswith("login_fail_admin.png")
            assert c.get(f"/ui/api/shot/{wrong['screenshot']}").headers["content-type"] == "image/png"
            bad = res["badsel"]
            assert "không thấy ô username" in bad["message"] and "#nope" in bad["message"], bad
    finally:
        lab.shutdown()
