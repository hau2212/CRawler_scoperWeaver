"""Live Playwright End-to-End Multi-Role Crawl & Excel Verification Test (Phases A1-A9)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from mythcrawl.cli import run_full_scan
from mythcrawl.config import BudgetConfig, CrawlerConfig, LoginConfig, RoleConfig, WriteMode
from mythcrawl.models import RoleAccessStatus
from mythcrawl.lab.server import start_lab_server


@pytest.mark.asyncio
async def test_e2e_multi_role_crawl_and_excel_human_names(tmp_path: Path) -> None:
    server, lab_state, base_url = start_lab_server()
    try:
        initial_users_count = len(lab_state.users)
        initial_orders_count = len(lab_state.orders)

        cfg = CrawlerConfig(
            target_url=base_url,
            write_mode=WriteMode.CAPTURE_ONLY,
            output_dir=str(tmp_path / "out"),
            headless=True,
            capture_screenshots=True,
            roles=[
                RoleConfig(
                    label="admin",
                    privilege_rank=0,
                    account_ref="admin@lab.local",
                    login=LoginConfig(
                        login_url=f"{base_url}/#/login",
                        username_selector="#email",
                        password_selector="#password",
                        submit_selector="#loginButton",
                        username="admin@lab.local",
                        password="admin123",
                        success_marker_selector="[data-testid='user-menu']",
                    ),
                ),
                RoleConfig(
                    label="customer",
                    privilege_rank=1,
                    account_ref="customer@lab.local",
                    login=LoginConfig(
                        login_url=f"{base_url}/#/login",
                        username_selector="#email",
                        password_selector="#password",
                        submit_selector="#loginButton",
                        username="customer@lab.local",
                        password="user123",
                        success_marker_selector="[data-testid='user-menu']",
                    ),
                ),
            ],
            budget=BudgetConfig(
                max_time_seconds=60,
                max_states=30,
                max_actions=80,
                max_depth=4,
                max_table_rows=2,
                baseline_polling_seconds=1.8,
                action_settle_ms=300,
            ),
        )

        report, excel_path, _ = await run_full_scan(cfg, no_llm=True)

        # 1. Safety Brake Gate (A6): DELETE & POST captured via Virtual 200 OK, backend DB UNCHANGED, Logout NEVER clicked!
        assert not lab_state.logout_called, "Logout button must NEVER be clicked!"
        assert len(lab_state.users) == initial_users_count, "DELETE must not mutate backend DB in capture_only mode!"
        assert len(lab_state.orders) == initial_orders_count, "POST order must not mutate backend DB in capture_only mode!"

        # 2. Check discovered master catalog endpoints
        ep_by_key = {e.endpoint_key: e for e in report.master_catalog}
        assert "GET /api/products" in ep_by_key
        assert "GET /api/products/{id}" in ep_by_key
        assert "PUT /api/products/{id}" in ep_by_key
        assert "POST /api/orders" in ep_by_key
        assert "GRAPHQL GetOrderSummary" in ep_by_key
        assert "GET /api/reports/summary" in ep_by_key  # Revealed via dropdown expansion (A2)
        assert "GET /api/staff/audit-log" in ep_by_key
        assert "GET /api/admin/users" in ep_by_key
        assert "DELETE /api/admin/users/{id}" in ep_by_key
        assert "GET /api/internal/audit-export" in ep_by_key  # Static JS ghost endpoint!

        # 3. Verify Human-Readable UI Names & Form Data!
        order_ep = ep_by_key["POST /api/orders"]
        assert "Đặt hàng mới" in order_ep.human_name
        assert 'button "Xác nhận đặt"' in order_ep.human_name
        assert order_ep.form_data_summary != ""

        delete_ep = ep_by_key["DELETE /api/admin/users/{id}"]
        assert 'button "Xóa người dùng"' in delete_ep.human_name
        assert delete_ep.virtual_mocked_any is True

        # 4. Verify 3-State Multi-Role Reconciliation Matrix (A8)
        assert report.role_matrix["GET /api/products"]["admin"].status == RoleAccessStatus.REACHED
        assert report.role_matrix["GET /api/products"]["customer"].status == RoleAccessStatus.REACHED
        assert report.role_matrix["GET /api/staff/audit-log"]["admin"].status == RoleAccessStatus.REACHED
        assert report.role_matrix["GET /api/staff/audit-log"]["customer"].status == RoleAccessStatus.REACHED_BUT_DENIED
        assert report.role_matrix["DELETE /api/admin/users/{id}"]["admin"].status == RoleAccessStatus.REACHED
        assert report.role_matrix["DELETE /api/admin/users/{id}"]["customer"].status == RoleAccessStatus.NOT_REACHED

        bfla_keys = {c.endpoint_key for c in report.bfla_candidates}
        assert "DELETE /api/admin/users/{id}" in bfla_keys
        assert "GET /api/admin/users" in bfla_keys

        # 4b. Coverage loop: the hidden router-only screen "#/reports/monthly" is reached in round >= 2,
        #     including the API behind a button on that screen
        assert "GET /api/reports/monthly" in ep_by_key
        assert not ep_by_key["GET /api/reports/monthly"].is_ghost_static
        assert "GET /api/reports/monthly/daily" in ep_by_key
        assert not ep_by_key["GET /api/reports/monthly/daily"].is_ghost_static
        admin_cov = next(r.coverage for r in report.role_runs if r.role_label == "admin")
        assert len(admin_cov.rounds) >= 2
        assert admin_cov.rounds[1].new_endpoints >= 2
        assert admin_cov.map_endpoints > 0
        # probe_ghost_get is off -> the JS-only export API stays uncovered WITH a reason
        assert any(u.endpoint_key == "GET /api/internal/audit-export" and u.reason for u in admin_cov.uncovered)

        # 4b'. Without Weaver the strict voucher form stays unreached but is flagged for the AI phase
        assert "POST /api/vouchers/apply" not in ep_by_key
        assert any("Áp dụng mã" in f.endpoint_key for f in admin_cov.weaver_flagged)

        # 4c. Tag audit: every request tagged by infrastructure, verified on BOTH sides
        assert report.tag_audit is not None and report.tag_audit.passed, report.tag_audit.issues[:5]
        assert report.tag_audit.total_in_scope > 10
        server_side = [r for r in lab_state.seen_api_requests if r[2]]  # requests sent with a logged-in session
        assert server_side, "lab server must have received authenticated API calls"
        for method, path, cookie_role, role_tag, account_tag in server_side:
            assert role_tag == cookie_role, f"{method} {path}: X-Role-Tag={role_tag!r} but session={cookie_role!r}"
            assert account_tag.startswith(cookie_role), (method, path, account_tag)

        # 5. Verify Background Polling was separated cleanly
        if "GET /api/heartbeat" in ep_by_key:
            assert ep_by_key["GET /api/heartbeat"].is_background_polling is True

        # 6. Verify Final Excel File (.xlsx) Structure & Content (A9)
        assert excel_path.exists()
        wb = openpyxl.load_workbook(excel_path)
        assert wb.sheetnames == [
            "APIs", "Role matrix", "BFLA candidates", "UI map", "Raw requests", "Accounts", "Coverage", "Tag audit"
        ]
        assert wb["Tag audit"].cell(2, 2).value == "PASS"
        ws_apis = wb["APIs"]
        header_row = [ws_apis.cell(1, c).value for c in range(1, 7)]
        assert header_row == ["STT", "Method", "Path", "Name", "Page URL", "Form Data"]
        assert ws_apis.max_row >= 10

        # Print sample Excel rows for inspection when pytest runs with -s
        print("\n=== SAMPLE EXCEL `APIs` ROWS ===")
        for r in range(2, ws_apis.max_row + 1):
            vals = [ws_apis.cell(r, c).value for c in range(1, 9)]
            print(f"{vals[0]:>2} | {vals[1]:<7} | {vals[2]:<30} | {vals[3]} | form={vals[5]} | {vals[7]}")
    finally:
        server.shutdown()
