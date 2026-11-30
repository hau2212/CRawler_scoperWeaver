"""Launcher-script helpers (`mythcrawl sw-status` / `sw-crawl` / login hints) against the fake ScopeWeaver."""

from __future__ import annotations

import pytest

from mythcrawl.serve import stackctl
from mythcrawl.serve.sw_bootstrap import bootstrap
from tests.test_sw_bootstrap import start_fake_scopeweaver

PW = "admin-pass-123"


@pytest.fixture()
def sw(monkeypatch):
    srv, st, url = start_fake_scopeweaver()
    bootstrap(url, PW, "http://mythcrawl:8765/mcp", "tok", "http://burp-bridge:9877/mcp",
              global_proxy="", target_hosts=["app.example.com"])
    monkeypatch.setenv("SCOPEWEAVER_URL", url)
    monkeypatch.setenv("SCOPEWEAVER_ADMIN_PASSWORD", PW)
    yield st
    srv.shutdown()


def test_sw_status_guides_until_llm_configured(sw) -> None:
    ok, lines = stackctl.sw_status("pentest")
    text = "\n".join(lines)
    assert not ok and "chưa có LLM" in text and "System → LLM" in text
    assert "✓ MCP mythcrawl: 16 tool" in text and "✓ Skill crawl-api-roles" in text
    sw["llm"] = {"configured": True, "provider": "zai", "model": "glm-4.6"}
    ok, lines = stackctl.sw_status("pentest")
    assert ok, lines
    assert lines[0] == "✓ LLM: zai / glm-4.6"


def test_start_crawl_sends_prompt_only_with_llm(sw, monkeypatch) -> None:
    form = {"target_url": "https://app.example.com/", "roles": [{"label": "admin"}, {"label": "user"}]}
    monkeypatch.setattr(stackctl, "console_form", lambda: form)
    with pytest.raises(RuntimeError, match="chưa có LLM"):
        stackctl.start_crawl("pentest")
    assert sw["conversations"] == []                     # no empty conversation left behind
    sw["llm"] = {"configured": True}
    res = stackctl.start_crawl("pentest", note="bỏ qua /reports")
    conv = sw["conversations"][0]
    assert conv["agent_key"] == "pentest" and "app.example.com" in conv["title"]
    msg = conv["msgs"][0]
    assert msg == res["prompt"]
    assert "crawl-api-roles" in msg and "KHÔNG truyền target_url" in msg and "bỏ qua /reports" in msg
    assert "mcp__mythcrawl__" in msg


def test_login_hints_match_failure_kinds() -> None:
    assert "JCrawl" in "\n".join(stackctl.login_hints("Burp chặn request: Request was dropped by Burp extension"))
    assert "Intercept" in "\n".join(stackctl.login_hints("Cannot reach target: timeout"))
    assert "Inspect" in "\n".join(stackctl.login_hints("Không thấy ô mật khẩu #pw"))
    tips = "\n".join(stackctl.login_hints("Đã bấm đăng nhập nhưng ... POST /Login → 302"))
    assert "để TRỐNG" in tips
