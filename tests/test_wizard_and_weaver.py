"""Step-by-step wizard <-> YAML round trip, and the 2-phase pipeline (algorithm first, then Weaver/AI)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from mythcrawl.cli import run_full_scan
from mythcrawl.config import BudgetConfig, CrawlerConfig, LoginConfig, RoleConfig, WeaverConfig, load_config
from mythcrawl.lab.server import start_lab_server
from mythcrawl.weaver.mock_gateway import mock_answer, start_mock_gateway
from mythcrawl.wizard import ScriptedAsker, run_wizard, save_config_yaml

WIZARD_ANSWERS = [
    "https://app.example.com",     # URL
    "api.example.com",             # extra scope hosts
    "2",                           # number of roles
    # role 1
    "admin", "matkhau", "admin@example.com", "S3cret!", None,  # label, auth method, user, password, login url
    "y", "#email", "#password", "#loginButton", "[data-testid='user-menu']",  # custom selectors + marker
    "y",                           # store password in env var
    "X-Ticket: PA-1",              # per-role tags
    # role 2
    "customer", "matkhau", "cus@example.com", "pw2", None, "n", "n", "",
    # tags
    None, None, "X-Pentest-Team: red; X-Project: PA-2026",
    # burp
    "",
    # safety & coverage
    None, "3", "n",
    # weaver
    "y", "http://127.0.0.1:8088", "gw-key",
    # budget, output dir
    "nhanh", "./out-demo",
]


def test_wizard_roundtrip_yaml_with_env_passwords(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asker = ScriptedAsker(list(WIZARD_ANSWERS))
    file_cfg, runtime_cfg, env_vars = run_wizard(asker=asker)
    assert not asker.answers, "every scripted answer must be consumed (prompt order changed?)"

    assert env_vars == {"MC_PASS_ADMIN": "S3cret!"}
    admin = file_cfg.ordered_roles()[0]
    assert admin.login.password == "${MC_PASS_ADMIN}"          # secret not written to the file
    assert runtime_cfg.ordered_roles()[0].login.password == "S3cret!"
    assert file_cfg.ordered_roles()[1].login.password == "pw2"  # user chose plain storage
    assert file_cfg.tag_headers_for_role(admin) == {
        "X-Pentest-Team": "red", "X-Project": "PA-2026", "X-Role-Tag": "admin",
        "X-Account-Tag": "admin@example.com", "X-Ticket": "PA-1",
    }
    assert "api.example.com" in file_cfg.scope_hosts
    assert file_cfg.weaver.enabled and file_cfg.weaver.phase == "after"
    assert file_cfg.coverage.max_rounds == 3 and file_cfg.budget.max_time_seconds == 180

    path = save_config_yaml(file_cfg, tmp_path / "config.yaml", env_vars)
    text = path.read_text(encoding="utf-8")
    assert "S3cret!" not in text and "${MC_PASS_ADMIN}" in text
    assert yaml.safe_load(text)["target_url"] == "https://app.example.com"

    with pytest.raises(ValueError, match="MC_PASS_ADMIN"):
        load_config(path)                                   # env var missing -> clear error
    monkeypatch.setenv("MC_PASS_ADMIN", "S3cret!")
    loaded = load_config(path)
    assert loaded.ordered_roles()[0].login.password == "S3cret!"
    assert loaded.tag_headers_for_role(loaded.ordered_roles()[0]) == runtime_cfg.tag_headers_for_role(
        runtime_cfg.ordered_roles()[0]
    )
    assert loaded.ordered_roles()[0].login.success_marker_selector == "[data-testid='user-menu']"

    # Edit mode: re-open the saved file, accept every default -> same config
    reopened = load_config(path, expand_env=False)
    edit_answers = [None] * 3 + [None] * 11 + [None] * 8 + [None] * 3 + [None] + [None] * 3 + [None] * 3 + [None, None]
    cfg2, _, env2 = run_wizard(base=reopened, asker=ScriptedAsker(edit_answers))
    assert cfg2.ordered_roles()[0].login.password == "${MC_PASS_ADMIN}"
    assert cfg2.tag_headers_for_role(cfg2.ordered_roles()[0]) == file_cfg.tag_headers_for_role(admin)
    assert cfg2.scope_hosts == file_cfg.scope_hosts and env2 == {}


def test_mock_weaver_reads_placeholder_example() -> None:
    res = mock_answer("generate_form_data", {"fields": [{"name": "code", "placeholder": "VD: SALE-2026"}]})
    assert res == {"values": {"code": "SALE-2026"}}
    assert mock_answer("classify_element", {"label": "Xóa tài khoản"}) == {"danger": "dangerous"}


@pytest.mark.asyncio
async def test_algorithm_first_then_weaver_finds_validated_form(tmp_path: Path) -> None:
    lab, lab_state, base_url = start_lab_server()
    gw, gw_url, gw_stats = start_mock_gateway()
    try:
        cfg = CrawlerConfig(
            target_url=base_url,
            output_dir=str(tmp_path / "out"),
            weaver=WeaverConfig(enabled=True, server_url=gw_url, api_key="t", cache_path=str(tmp_path / "c.json")),
            roles=[
                RoleConfig(
                    label="admin", privilege_rank=0,
                    login=LoginConfig(login_url=f"{base_url}/#/login", username_selector="#email",
                                      password_selector="#password", submit_selector="#loginButton",
                                      username="admin@lab.local", password="admin123",
                                      success_marker_selector="[data-testid='user-menu']"),
                )
            ],
            budget=BudgetConfig(max_time_seconds=60, max_states=30, max_actions=80, max_depth=4,
                                baseline_polling_seconds=1.0, action_settle_ms=300),
        )
        report, _, _ = await run_full_scan(cfg, no_llm=False)
        ep = {e.endpoint_key: e for e in report.master_catalog}

        # The voucher form only accepts "ABCD-1234": algorithm phase fails, Weaver phase succeeds
        assert "POST /api/vouchers/apply" in ep
        voucher = ep["POST /api/vouchers/apply"]
        assert voucher.found_in_phase == "weaver"
        assert "SALE-2026" in voucher.form_data_summary
        assert ep["GET /api/products"].found_in_phase == "algorithm"

        cov = report.role_runs[0].coverage
        assert cov.weaver_status == "đã chạy" and cov.weaver_new_endpoints >= 1
        assert any("Áp dụng mã" in f.endpoint_key for f in cov.weaver_flagged)
        # Algorithm phase never talked to the LLM; the AI phase only asked for the flagged form
        assert gw_stats.get("generate_form_data", 0) >= 1
        assert "classify_element" not in gw_stats
        assert report.tag_audit.passed
    finally:
        gw.shutdown()
        lab.shutdown()


def test_wizard_token_mode_keeps_secrets_out_of_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answers = [
        "https://app.example.com", "", "2",
        # role 1: SSO -> paste a JWT header + cookie, check URL, secrets in env vars
        "admin", "token", "admin@corp", "Authorization: Bearer eyJhbGciOi.TEST", "SESSION=abc123",
        "access_token=eyJ.LS", "/api/me", "y", "",
        # role 2: manual browser login (SSO/MFA)
        "staff", "thucong", "staff@corp", "/api/me", "",
        None, None, "", "", None, None, "n", "n", "nhanh", str(tmp_path / "out"),
        "n",   # don't open the browser now (manual login prompt)
    ]
    asker = ScriptedAsker(answers)
    file_cfg, runtime_cfg, env_vars = run_wizard(asker=asker, manual_login=lambda cfg, lbl: True)
    admin_f, staff_f = file_cfg.ordered_roles()
    admin_r = runtime_cfg.ordered_roles()[0]
    assert admin_f.auth_method() == "session" and staff_f.auth_method() == "manual"
    assert admin_f.extra_headers == {"Authorization": "${MC_TOKEN_ADMIN_AUTHORIZATION}"}
    assert admin_r.extra_headers == {"Authorization": "Bearer eyJhbGciOi.TEST"}
    assert admin_r.cookies == [{"name": "SESSION", "value": "abc123"}]
    assert admin_r.local_storage == {"access_token": "eyJ.LS"}
    assert admin_f.session_check_url == "/api/me" and staff_f.manual_login
    assert file_cfg.tag_headers_for_role(admin_f)["X-Account-Tag"] == "admin@corp"

    path = save_config_yaml(file_cfg, tmp_path / "c.yaml", env_vars)
    text = path.read_text(encoding="utf-8")
    for secret in ("eyJhbGciOi.TEST", "abc123", "eyJ.LS"):
        assert secret not in text
    for k, v in env_vars.items():
        monkeypatch.setenv(k, v)
    loaded = load_config(path)
    assert loaded.ordered_roles()[0].extra_headers == admin_r.extra_headers
    assert loaded.ordered_roles()[0].cookies == admin_r.cookies
    assert loaded.ordered_roles()[1].manual_login is True


def test_interactive_menu_dispatch() -> None:
    from mythcrawl.guide import guide_markdown, interactive_menu

    called = []
    answers = iter(["1", "0"])
    interactive_menu({"1": ("demo", lambda: called.append(1))}, ask=lambda *a, **k: next(answers))
    assert called == [1]
    assert "Cách xác thực" in guide_markdown()
