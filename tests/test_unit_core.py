"""Unit tests validating Phase A0, A3, A6, A7, A8, A9 and B0 fallback/circuit-breaker gates."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import openpyxl
import pytest
from pydantic import ValidationError

from mythcrawl.analysis.normalizer import (
    build_endpoint_key,
    extract_graphql_operation,
    merge_role_requests,
    normalize_path_template,
)
from mythcrawl.analysis.reconciler import reconcile_multi_role_runs
from mythcrawl.config import CrawlerConfig, RoleConfig, WeaverConfig
from mythcrawl.engine.state_manager import build_human_action_name, normalize_url
from mythcrawl.logging_utils import JsonlLogger
from mythcrawl.models import (
    ActionStep,
    CapturedRequest,
    DangerDecision,
    ElementInfo,
    RoleAccessStatus,
    RoleRun,
    TriggerType,
)
from mythcrawl.network.safety import classify_element_heuristic
from mythcrawl.output.excel_builder import build_excel_report
from mythcrawl.weaver.bridge import WeaverBridge


def test_a0_config_validation_and_role_ordering() -> None:
    cfg = CrawlerConfig(
        target_url="http://127.0.0.1:3000",
        roles=[
            RoleConfig(label="guest", privilege_rank=2),
            RoleConfig(label="admin", privilege_rank=0),
            RoleConfig(label="staff", privilege_rank=1),
        ],
    )
    assert [r.label for r in cfg.ordered_roles()] == ["admin", "staff", "guest"]
    assert "127.0.0.1:3000" in cfg.scope_hosts

    with pytest.raises(ValidationError):
        CrawlerConfig(target_url="not-a-url", roles=[RoleConfig(label="admin", privilege_rank=0)])


def test_a3_hash_url_normalization_and_human_name_3_layers() -> None:
    assert normalize_url("http://app.local/#/orders/12345?page=2&_t=999") == "/orders/{id}?page=%7B%23%7D"

    step1 = ActionStep(
        step_index=1,
        page_url="http://app.local/#/dashboard",
        kind="tab",
        label="Đơn hàng",
    )
    el = ElementInfo(
        signature="btn|save",
        kind="button",
        label="Lưu",
        ui_regions=['popup "Cập nhật đơn"'],
        row_context="dòng 1",
    )
    name = build_human_action_name(
        page_url="http://app.local/#/dashboard",
        page_title_label="Quản lý đơn hàng",
        click_path=[step1],
        element=el,
    )
    assert name == '/ > Quản lý đơn hàng > tab "Đơn hàng" > popup "Cập nhật đơn" > dòng 1 button "Lưu"'


def test_a6_safety_classifier_multilingual_and_unknown() -> None:
    assert classify_element_heuristic(ElementInfo(signature="1", label="Xóa tài khoản")) == DangerDecision.DANGEROUS
    assert classify_element_heuristic(ElementInfo(signature="2", label="Logout")) == DangerDecision.DANGEROUS
    assert classify_element_heuristic(ElementInfo(signature="3", label="Xem chi tiết")) == DangerDecision.SAFE
    assert classify_element_heuristic(ElementInfo(signature="4", label="Xử lý mã XYZ")) == DangerDecision.UNKNOWN


def test_a7_normalization_merge_50_products_and_graphql() -> None:
    assert normalize_path_template("/api/Products/550e8400-e29b-41d4-a716-446655440000") == "/api/Products/{id}"
    assert normalize_path_template("/api/Items/507f1f77bcf86cd799439011") == "/api/Items/{id}"

    reqs = [
        CapturedRequest(
            request_id=f"r_{i}",
            role_label="admin",
            method="GET",
            url=f"http://app.local/api/Products/{i}",
            path_template=normalize_path_template(f"/api/Products/{i}"),
            endpoint_key=build_endpoint_key("GET", "/api/Products/{id}"),
            status_code=200,
            source_state_id="s1",
            human_action_name='/ > Trang chủ > button "Xem chi tiết"',
        )
        for i in range(1, 51)
    ]
    reqs.append(
        CapturedRequest(
            request_id="r_put",
            role_label="admin",
            method="PUT",
            url="http://app.local/api/Products/1",
            path_template="/api/Products/{id}",
            endpoint_key=build_endpoint_key("PUT", "/api/Products/{id}"),
            status_code=200,
            source_state_id="s1",
            human_action_name='/ > Trang chủ > dòng 1 button "Sửa (icon)"',
        )
    )
    merged = merge_role_requests(reqs, role_label="admin")
    assert len(merged) == 2
    get_ep = next(e for e in merged if e.method == "GET")
    put_ep = next(e for e in merged if e.method == "PUT")
    assert get_ep.hit_count == 50
    assert put_ep.hit_count == 1

    gql_op = extract_graphql_operation("http://app.local/graphql", json.dumps({"operationName": "GetOrders"}))
    assert gql_op == "GetOrders"


def test_a8_a9_reconciliation_and_excel_columns(tmp_path: Path) -> None:
    admin_eps = merge_role_requests(
        [
            CapturedRequest(
                request_id="adm_1",
                role_label="admin",
                method="GET",
                url="http://app.local/api/products",
                path_template="/api/products",
                endpoint_key="GET /api/products",
                status_code=200,
                source_state_id="s_home",
                human_action_name="/ > Trang chủ > page load",
                trigger_type=TriggerType.PAGE_LOAD,
            ),
            CapturedRequest(
                request_id="adm_2",
                role_label="admin",
                method="DELETE",
                url="http://app.local/api/admin/users/42",
                path_template="/api/admin/users/{id}",
                endpoint_key="DELETE /api/admin/users/{id}",
                status_code=200,
                virtual_200_mocked=True,
                aborted=True,
                source_state_id="s_admin",
                human_action_name='/ > Quản trị > button "Xóa người dùng"',
            ),
        ],
        role_label="admin",
    )
    user_eps = merge_role_requests(
        [
            CapturedRequest(
                request_id="usr_1",
                role_label="customer",
                method="GET",
                url="http://app.local/api/products",
                path_template="/api/products",
                endpoint_key="GET /api/products",
                status_code=200,
                source_state_id="s_home",
                human_action_name="/ > Trang chủ > page load",
                trigger_type=TriggerType.PAGE_LOAD,
            ),
            # Lower role exclusive endpoint -> master must UNION (never shrink)
            CapturedRequest(
                request_id="usr_2",
                role_label="customer",
                method="GET",
                url="http://app.local/api/customer/loyalty",
                path_template="/api/customer/loyalty",
                endpoint_key="GET /api/customer/loyalty",
                status_code=200,
                source_state_id="s_loyal",
                human_action_name='/ > Điểm thưởng > button "Xem điểm"',
            ),
        ],
        role_label="customer",
    )

    report = reconcile_multi_role_runs(
        "http://app.local",
        [
            RoleRun(role_label="admin", privilege_rank=0, endpoints=admin_eps),
            RoleRun(role_label="customer", privilege_rank=1, endpoints=user_eps),
        ],
    )
    keys = {e.endpoint_key for e in report.master_catalog}
    assert keys == {"GET /api/products", "DELETE /api/admin/users/{id}", "GET /api/customer/loyalty"}
    assert report.role_matrix["DELETE /api/admin/users/{id}"]["admin"].status == RoleAccessStatus.REACHED
    assert report.role_matrix["DELETE /api/admin/users/{id}"]["customer"].status == RoleAccessStatus.NOT_REACHED
    assert any(c.endpoint_key == "DELETE /api/admin/users/{id}" for c in report.bfla_candidates)

    xlsx = build_excel_report(report, [], tmp_path / "out.xlsx")
    wb = openpyxl.load_workbook(xlsx)
    assert wb.sheetnames == [
        "APIs", "Role matrix", "BFLA candidates", "UI map", "Raw requests", "Accounts", "Coverage", "Tag audit"
    ]
    headers = [cell.value for cell in wb["APIs"][1]]
    assert headers[:4] == ["STT", "Method", "Path", "Name"]


@pytest.mark.asyncio
async def test_b0_llm_invalid_json_fallback_and_circuit_breaker(tmp_path: Path) -> None:
    """Phase B0 Gate: malformed JSON triggers deterministic fallback + circuit breaker without crashing."""

    class BadGatewayHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def do_POST(self) -> None:
            if self.path.endswith("/good"):
                body = json.dumps({"result": {"danger": "safe"}, "tokens_used": 12}).encode("utf-8")
            else:
                # Malformed schema (missing required `danger` key)
                body = json.dumps({"result": {"wrong_key": "garbage"}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), BadGatewayHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        logger = JsonlLogger(tmp_path / "llm.jsonl")
        bridge = WeaverBridge(
            WeaverConfig(
                enabled=True,
                server_url=f"http://127.0.0.1:{port}",
                circuit_breaker_threshold=2,
                cache_path=str(tmp_path / "cache.json"),
            ),
            logger=logger,
        )
        el1 = ElementInfo(signature="unk_1", label="Nút lạ 1")
        el2 = ElementInfo(signature="unk_2", label="Nút lạ 2")

        # Invalid schema -> falls back safely to DANGEROUS
        assert await bridge.classify_element(el1, "Home", "/home") == DangerDecision.DANGEROUS
        assert not bridge.circuit_open
        assert await bridge.classify_element(el2, "Home", "/home") == DangerDecision.DANGEROUS
        # After 2 consecutive errors, circuit breaker opens and disables further LLM calls
        assert bridge.circuit_open
        assert not bridge.active
    finally:
        srv.shutdown()


def test_tag_headers_overwrite_and_audit_detects_problems() -> None:
    from mythcrawl.analysis.tag_audit import audit_tags
    from mythcrawl.config import TaggingConfig
    from mythcrawl.models import CapturedRequest
    from mythcrawl.network.capture import apply_tag_headers, session_fingerprint

    cfg = CrawlerConfig(
        target_url="http://app.local",
        tagging=TaggingConfig(static_headers={"X-Pentest": "team-a"}),
        roles=[
            RoleConfig(label="admin", privilege_rank=0, account_ref="admin1"),
            RoleConfig(label="user", privilege_rank=1, account_ref="user1", tag_headers={"X-Ticket": "PA-1"}),
        ],
    )
    tags = cfg.tag_headers_for_role(cfg.roles[1])
    assert tags == {"X-Pentest": "team-a", "X-Role-Tag": "user", "X-Account-Tag": "user1", "X-Ticket": "PA-1"}

    # Page/agent-set header with the same name (any case) is overwritten, never duplicated
    out = apply_tag_headers({"x-role-tag": "admin", "accept": "*/*", ":authority": "x"}, tags)
    assert out["X-Role-Tag"] == "user" and "x-role-tag" not in out and ":authority" not in out

    fp_a = session_fingerprint({"cookie": "sid=A"})
    fp_b = session_fingerprint({"Cookie": "sid=B"})
    assert fp_a and fp_b and fp_a != fp_b and session_fingerprint({}) == ""

    def rec(rid, role, applied, fp):
        return CapturedRequest(request_id=rid, role_label=role, method="GET", url="http://app.local/api/x",
                               applied_tags=applied, session_fingerprint=fp)

    good_admin = cfg.tag_headers_for_role(cfg.roles[0])
    records = [
        rec("1", "admin", good_admin, fp_a),
        rec("2", "user", tags, fp_b),
        rec("3", "user", {}, fp_b),                                   # missing
        rec("4", "user", {**tags, "X-Role-Tag": "admin"}, fp_b),     # wrong value
        rec("5", "user", tags, fp_a),                                 # admin session used by user
    ]
    report = audit_tags(cfg, records)
    assert report.total_in_scope == 5
    assert report.missing_tag == 1 and report.wrong_tag == 1
    assert report.session_mixups == 2  # both sides of the shared admin session are flagged
    assert not report.passed


def test_static_scanner_collects_routes_and_probe_candidates() -> None:
    from mythcrawl.network.static_js import StaticJsScanner

    cfg = CrawlerConfig(target_url="http://app.local/", roles=[RoleConfig(label="a", privilege_rank=0)])
    sc = StaticJsScanner(cfg)
    sc.scan_js_text(
        "http://app.local/app.js",
        """const R = ["#/home", "#/reports/monthly", "#/login"];
           const routes = [{ path: "/orders" }, { path: "/orders/:id" }];
           fetch("/api/orders"); fetch("/api/users/delete"); fetch(`/api/items/${id}`);
           const x = "http://app.local/api/v2/stats"; const y = "https://evil.example/api/steal";""",
    )
    assert "http://app.local/#/reports/monthly" in sc.routes
    assert not any("login" in r for r in sc.routes)
    assert "http://app.local/#/orders" in sc.routes and not any(":id" in r for r in sc.routes)
    keys = dict(sc.probe_candidates(set()))
    assert "GET /api/orders" in keys and "GET /api/v2/stats" in keys
    assert "GET /api/users/delete" not in keys          # destructive -> never probed
    assert not any("{id}" in k for k in keys)          # needs a real id -> never probed
    assert not any("steal" in k for k in sc.map_keys())  # out-of-scope host ignored
