"""Skip-login roles (SSO / MFA): JWT header, session cookie, saved manual session, and expired/invalid tokens."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlparse

import pytest

from mythcrawl.cli import run_full_scan
from mythcrawl.config import BudgetConfig, CoverageConfig, CrawlerConfig, RoleConfig
from mythcrawl.lab.server import start_lab_server
from mythcrawl.models import RoleAccessStatus

BUDGET = BudgetConfig(max_time_seconds=45, max_states=20, max_actions=50, max_depth=3,
                      baseline_polling_seconds=1.0, action_settle_ms=250)


@pytest.mark.asyncio
async def test_header_and_cookie_sessions_skip_login(tmp_path: Path) -> None:
    lab, lab_state, base_url = start_lab_server()
    try:
        cfg = CrawlerConfig(
            target_url=base_url,
            output_dir=str(tmp_path / "out"),
            coverage=CoverageConfig(max_rounds=2),
            roles=[
                # JWT-style header, as if copied from a browser after SSO
                RoleConfig(label="admin", privilege_rank=0, account_ref="admin@corp",
                           extra_headers={"Authorization": "Bearer lab-admin-token"},
                           session_check_url="/api/auth/me"),
                # Session cookie pasted from DevTools
                RoleConfig(label="customer", privilege_rank=1, account_ref="cus@corp",
                           cookies=[{"name": "session_role", "value": "customer"}],
                           session_check_url="/api/auth/me"),
            ],
            budget=BUDGET,
        )
        report, _, _ = await run_full_scan(cfg, no_llm=True)
        runs = {r.role_label: r for r in report.role_runs}
        assert runs["admin"].stop_reason != "authentication_failed", runs["admin"].unexplored_notes
        assert runs["customer"].stop_reason != "authentication_failed", runs["customer"].unexplored_notes

        assert report.role_matrix["GET /api/admin/users"]["admin"].status == RoleAccessStatus.REACHED
        assert report.role_matrix["GET /api/products"]["customer"].status == RoleAccessStatus.REACHED
        assert not lab_state.logout_called
        assert report.tag_audit is not None and report.tag_audit.passed

        # The login form was never used, and the server saw every authenticated call with the right tags
        assert not any(p == "/api/auth/login" for _, p, *_ in lab_state.seen_api_requests)
        authed = [r for r in lab_state.seen_api_requests if r[2]]
        assert {r[2] for r in authed} == {"admin", "customer"}
        assert all(r[3] == r[2] for r in authed)
        assert all(r[4] in ("admin@corp", "cus@corp") for r in authed)

        # The token is stamped by the route guard on in-scope requests only
        admin_recs = [json.loads(l) for l in (tmp_path / "out" / "api_capture_admin.jsonl").read_text().splitlines()]
        assert admin_recs and all(urlparse(r["url"]).netloc == urlparse(base_url).netloc for r in admin_recs)
        assert all(r["auth_type"] == "bearer" for r in admin_recs)
    finally:
        lab.shutdown()


@pytest.mark.asyncio
async def test_invalid_token_stops_role_with_clear_reason(tmp_path: Path) -> None:
    lab, _state, base_url = start_lab_server()
    try:
        cfg = CrawlerConfig(
            target_url=base_url,
            output_dir=str(tmp_path / "out"),
            roles=[RoleConfig(label="admin", privilege_rank=0, extra_headers={"Authorization": "Bearer expired"},
                              session_check_url="/api/auth/me")],
            budget=BUDGET,
        )
        report, _, _ = await run_full_scan(cfg, no_llm=True)
        run = report.role_runs[0]
        assert run.stop_reason == "authentication_failed"
        assert any("HTTP 401" in n for n in run.unexplored_notes)
    finally:
        lab.shutdown()


@pytest.mark.asyncio
async def test_manual_login_session_is_reused_and_missing_session_is_reported(tmp_path: Path) -> None:
    lab, _state, base_url = start_lab_server()
    try:
        host = urlparse(base_url).hostname
        state_file = tmp_path / "admin_state.json"
        # What `mythcrawl login` writes after a human finishes SSO in the browser
        state_file.write_text(json.dumps({
            "cookies": [{"name": "session_role", "value": "admin", "domain": host, "path": "/", "expires": -1,
                         "httpOnly": False, "secure": False, "sameSite": "Lax"}],
            "origins": [],
        }))
        cfg = CrawlerConfig(
            target_url=base_url,
            output_dir=str(tmp_path / "out"),
            coverage=CoverageConfig(max_rounds=1),
            roles=[
                RoleConfig(label="admin", privilege_rank=0, manual_login=True, storage_state_path=str(state_file),
                           session_check_url="/api/auth/me"),
                RoleConfig(label="staff", privilege_rank=1, manual_login=True,
                           storage_state_path=str(tmp_path / "missing.json")),
            ],
            budget=BUDGET,
        )
        report, _, _ = await run_full_scan(cfg, no_llm=True)
        runs = {r.role_label: r for r in report.role_runs}
        assert report.role_matrix["GET /api/admin/users"]["admin"].status == RoleAccessStatus.REACHED
        assert runs["staff"].stop_reason == "authentication_failed"
        assert any("mythcrawl login" in n for n in runs["staff"].unexplored_notes)
    finally:
        lab.shutdown()
