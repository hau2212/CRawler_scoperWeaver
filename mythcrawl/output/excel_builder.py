"""6-Sheet Excel Output Builder prioritizing human-reproducible APIs (STT, Method, Path, Name) (Phase A9)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from mythcrawl.models import CapturedRequest, ReconciliationReport, RoleAccessStatus

HEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Calibri", size=10, color="0F172A")
BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="0F172A")
LINK_FONT = Font(name="Calibri", size=10, color="2563EB", underline="single")

FILL_REACHED = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
FILL_DENIED = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
FILL_NOT_REACHED = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
FILL_GHOST = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
FILL_BANNER = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")

THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)


def _excel_safe(value: Any) -> Any:
    """Prevent accidental Excel formula execution (=, +, -, @) while keeping strings readable."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def _style_header_row(ws, row_idx: int, col_count: int) -> None:
    ws.row_dimensions[row_idx].height = 24
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER


def _apply_column_widths(ws, widths: List[int]) -> None:
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width


def build_excel_report(
    report: ReconciliationReport,
    raw_requests: List[CapturedRequest],
    excel_path: Path,
) -> Path:
    """Build 6-sheet Excel report ready for human auditors AND downstream AuthZ replay (Phase A9).

    Sheets:
      1. APIs            — STT | Method | Path | Name (/ > home > button "A") | Page URL | Form Data | ...
      2. Role matrix     — Endpoint x Role 3-state matrix (reached / reached_but_denied / not_reached)
      3. BFLA candidates — Pre-filtered BFLA + BOLA candidates for AuthZ verification
      4. UI map          — State -> UI Action Trail -> API
      5. Raw requests    — Full request log with Request ID traceability
      6. Accounts        — Role summary, coverage %, budget used, stop reason
    """
    excel_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    # ------------------------------------------------------------------
    # Sheet 1: APIs (Primary Human-Reproducible API Catalog)
    # ------------------------------------------------------------------
    ws_apis = wb.active
    ws_apis.title = "APIs"
    api_headers = [
        "STT",
        "Method",
        "Path",
        "Name",
        "Page URL",
        "Form Data",
        "Trigger",
        "Role Status Summary",
        "Sample URL",
        "Query Params",
        "Body Schema / Sample",
        "Content-Type",
        "Auth Type",
        "HTTP Statuses",
        "Count",
        "Aborted / Mocked",
        "Screenshot",
        "Found by",
    ]
    ws_apis.append(api_headers)
    _style_header_row(ws_apis, 1, len(api_headers))

    for idx, ep in enumerate(report.master_catalog, start=1):
        role_map = report.role_matrix.get(ep.endpoint_key, {})
        summary_parts = []
        for r_lbl in report.roles_order:
            st = role_map.get(r_lbl)
            if st:
                codes = ",".join(str(c) for c in st.http_status_seen)
                suffix = f" ({codes})" if codes else ""
                summary_parts.append(f"{r_lbl}: {st.status.value}{suffix}")
        role_summary = " | ".join(summary_parts)

        body_desc = ""
        if ep.body_schema_keys:
            body_desc = "keys: " + ", ".join(ep.body_schema_keys)
            if ep.sample_body:
                body_desc += " | sample: " + ep.sample_body[:160]
        elif ep.sample_body:
            body_desc = ep.sample_body[:200]

        abort_flag = "VIRTUAL_200" if ep.virtual_mocked_any else ("ABORTED" if ep.aborted_any else "LIVE")
        statuses_str = ", ".join(str(s) for s in ep.http_statuses_seen) if ep.http_statuses_seen else "-"

        row_values = [
            idx,
            _excel_safe(ep.method),
            _excel_safe(ep.path_template),
            _excel_safe(ep.human_name),
            _excel_safe(ep.page_url),
            _excel_safe(ep.form_data_summary),
            _excel_safe(ep.trigger_type.value),
            _excel_safe(role_summary),
            _excel_safe(ep.sample_url),
            _excel_safe(", ".join(ep.query_param_keys)),
            _excel_safe(body_desc),
            _excel_safe(ep.content_type),
            _excel_safe(ep.auth_type),
            _excel_safe(statuses_str),
            ep.hit_count,
            abort_flag,
            "",
            {"algorithm": "Thuật toán", "weaver": "Weaver (AI)"}.get(ep.found_in_phase, "Bản đồ JS/OpenAPI"),
        ]
        ws_apis.append(row_values)
        r_num = idx + 1
        for c_num in range(1, len(api_headers) + 1):
            cell = ws_apis.cell(row=r_num, column=c_num)
            cell.font = BOLD_FONT if c_num in (2, 4) else BODY_FONT
            cell.alignment = Alignment(
                horizontal="center" if c_num in (1, 2, 7, 14, 15, 16) else "left",
                vertical="top",
                wrap_text=True,
            )
            cell.border = THIN_BORDER
            if ep.is_ghost_static:
                cell.fill = FILL_GHOST

        if ep.screenshot_path:
            shot_cell = ws_apis.cell(row=r_num, column=api_headers.index("Screenshot") + 1)
            try:
                rel = os.path.relpath(ep.screenshot_path, excel_path.parent)
            except ValueError:
                rel = ep.screenshot_path
            shot_cell.value = "Xem ảnh nút"
            shot_cell.hyperlink = rel
            shot_cell.font = LINK_FONT

    ws_apis.freeze_panes = "E2"
    ws_apis.auto_filter.ref = f"A1:{get_column_letter(len(api_headers))}{max(2, len(report.master_catalog) + 1)}"
    _apply_column_widths(ws_apis, [6, 11, 34, 54, 30, 28, 15, 36, 36, 18, 30, 18, 14, 14, 8, 15, 14])

    # ------------------------------------------------------------------
    # Sheet 2: Role matrix (Most important for AuthZ)
    # ------------------------------------------------------------------
    ws_matrix = wb.create_sheet("Role matrix")
    ws_matrix.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(6, 5 + len(report.roles_order)))
    banner = ws_matrix.cell(row=1, column=1, value=_excel_safe(report.boundary_disclaimer))
    banner.fill = FILL_BANNER
    banner.font = Font(name="Calibri", size=10, italic=True, color="1E3A8A")
    banner.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws_matrix.row_dimensions[1].height = 30

    matrix_headers = ["STT", "Method", "Path", "Name", "Discovered By"] + list(report.roles_order)
    ws_matrix.append(matrix_headers)
    _style_header_row(ws_matrix, 2, len(matrix_headers))

    for idx, ep in enumerate(report.master_catalog, start=1):
        role_map = report.role_matrix.get(ep.endpoint_key, {})
        row = [
            idx,
            _excel_safe(ep.method),
            _excel_safe(ep.path_template),
            _excel_safe(ep.human_name),
            _excel_safe(ep.discovered_by),
        ]
        for r_lbl in report.roles_order:
            st = role_map.get(r_lbl)
            row.append(st.status.value if st else RoleAccessStatus.NOT_REACHED.value)
        ws_matrix.append(row)
        r_num = idx + 2
        for c_num in range(1, len(matrix_headers) + 1):
            cell = ws_matrix.cell(row=r_num, column=c_num)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(
                horizontal="center" if c_num in (1, 2) or c_num > 5 else "left",
                vertical="top",
                wrap_text=True,
            )
            if c_num > 5:
                val = str(cell.value)
                if val == RoleAccessStatus.REACHED.value:
                    cell.fill = FILL_REACHED
                elif val == RoleAccessStatus.REACHED_BUT_DENIED.value:
                    cell.fill = FILL_DENIED
                elif val == RoleAccessStatus.NOT_REACHED.value:
                    cell.fill = FILL_NOT_REACHED

    ws_matrix.freeze_panes = "E3"
    ws_matrix.auto_filter.ref = f"A2:{get_column_letter(len(matrix_headers))}{max(3, len(report.master_catalog) + 2)}"
    _apply_column_widths(ws_matrix, [6, 11, 34, 48, 16] + [18 for _ in report.roles_order])

    # ------------------------------------------------------------------
    # Sheet 3: BFLA candidates (plus BOLA object-level candidates)
    # ------------------------------------------------------------------
    ws_bfla = wb.create_sheet("BFLA candidates")
    bfla_headers = [
        "STT",
        "Candidate Type",
        "Method",
        "Path",
        "Name",
        "Higher Role",
        "Lower Role",
        "Higher Status",
        "Lower Status",
        "Sample Request ID",
        "Sample URL",
        "Owner Live IDs",
        "Note",
    ]
    ws_bfla.append(bfla_headers)
    _style_header_row(ws_bfla, 1, len(bfla_headers))

    all_candidates = list(report.bfla_candidates) + list(report.bola_candidates)
    for idx, cand in enumerate(all_candidates, start=1):
        ws_bfla.append(
            [
                idx,
                cand.candidate_type,
                _excel_safe(cand.method),
                _excel_safe(cand.path_template),
                _excel_safe(cand.human_name),
                _excel_safe(cand.higher_role),
                _excel_safe(cand.lower_role),
                cand.higher_role_status,
                cand.lower_role_status,
                _excel_safe(cand.sample_request_id),
                _excel_safe(cand.sample_url),
                _excel_safe(", ".join(cand.owner_live_ids)),
                _excel_safe(cand.note),
            ]
        )
        r_num = idx + 1
        for c_num in range(1, len(bfla_headers) + 1):
            cell = ws_bfla.cell(row=r_num, column=c_num)
            cell.font = BOLD_FONT if c_num == 2 else BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(
                horizontal="center" if c_num in (1, 2, 3, 6, 7, 8, 9) else "left",
                vertical="top",
                wrap_text=True,
            )
            if c_num == 9 and cand.lower_role_status == RoleAccessStatus.NOT_REACHED.value:
                cell.fill = FILL_NOT_REACHED

    ws_bfla.freeze_panes = "E2"
    ws_bfla.auto_filter.ref = f"A1:{get_column_letter(len(bfla_headers))}{max(2, len(all_candidates) + 1)}"
    _apply_column_widths(ws_bfla, [6, 15, 11, 32, 46, 14, 14, 15, 15, 22, 34, 24, 42])

    # ------------------------------------------------------------------
    # Sheet 4: UI map (State -> Element -> API)
    # ------------------------------------------------------------------
    ws_ui = wb.create_sheet("UI map")
    ui_headers = [
        "STT",
        "Role",
        "State ID",
        "Trigger",
        "UI Action Name",
        "Method",
        "Path",
        "Page URL",
        "Form Data",
        "Sample Request ID",
    ]
    ws_ui.append(ui_headers)
    _style_header_row(ws_ui, 1, len(ui_headers))

    seen_ui_rows = set()
    ui_idx = 0
    for req in raw_requests:
        dedup_key = (req.role_label, req.source_state_id, req.human_action_name, req.endpoint_key)
        if dedup_key in seen_ui_rows:
            continue
        seen_ui_rows.add(dedup_key)
        ui_idx += 1
        ws_ui.append(
            [
                ui_idx,
                _excel_safe(req.role_label),
                _excel_safe(req.source_state_id),
                _excel_safe(req.trigger_type.value),
                _excel_safe(req.human_action_name),
                _excel_safe(req.method),
                _excel_safe(req.path_template),
                _excel_safe(req.source_page_url),
                _excel_safe(req.form_data_summary),
                _excel_safe(req.request_id),
            ]
        )
        r_num = ui_idx + 1
        for c_num in range(1, len(ui_headers) + 1):
            cell = ws_ui.cell(row=r_num, column=c_num)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(
                horizontal="center" if c_num in (1, 2, 4, 6) else "left",
                vertical="top",
                wrap_text=True,
            )

    ws_ui.freeze_panes = "E2"
    ws_ui.auto_filter.ref = f"A1:{get_column_letter(len(ui_headers))}{max(2, ui_idx + 1)}"
    _apply_column_widths(ws_ui, [6, 12, 18, 14, 52, 11, 32, 30, 26, 22])

    # ------------------------------------------------------------------
    # Sheet 5: Raw requests
    # ------------------------------------------------------------------
    ws_raw = wb.create_sheet("Raw requests")
    raw_headers = [
        "Request ID",
        "Role",
        "Timestamp",
        "Method",
        "Path Template",
        "Full URL",
        "Status",
        "Aborted / Mocked",
        "Auth Type",
        "Source State ID",
        "UI Action Name",
        "Request Body",
        "Response Preview",
        "Applied Tags",
        "Round",
    ]
    ws_raw.append(raw_headers)
    _style_header_row(ws_raw, 1, len(raw_headers))

    for idx, req in enumerate(raw_requests, start=1):
        abort_str = "VIRTUAL_200" if req.virtual_200_mocked else ("ABORTED" if req.aborted else "LIVE")
        ws_raw.append(
            [
                _excel_safe(req.request_id),
                _excel_safe(req.role_label),
                _excel_safe(req.timestamp),
                _excel_safe(req.method),
                _excel_safe(req.path_template),
                _excel_safe(req.url),
                req.status_code if req.status_code is not None else "-",
                abort_str,
                _excel_safe(req.auth_type),
                _excel_safe(req.source_state_id),
                _excel_safe(req.human_action_name),
                _excel_safe(req.request_body[:500]),
                _excel_safe(req.response_body_preview[:500]),
                _excel_safe("; ".join(f"{k}: {v}" for k, v in req.applied_tags.items()) or "(không có tag)"),
                req.crawl_round,
            ]
        )
        r_num = idx + 1
        for c_num in range(1, len(raw_headers) + 1):
            cell = ws_raw.cell(row=r_num, column=c_num)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(
                horizontal="center" if c_num in (2, 4, 7, 8, 9) else "left",
                vertical="top",
                wrap_text=True,
            )

    ws_raw.freeze_panes = "E2"
    ws_raw.auto_filter.ref = f"A1:{get_column_letter(len(raw_headers))}{max(2, len(raw_requests) + 1)}"
    _apply_column_widths(ws_raw, [22, 12, 24, 10, 30, 38, 9, 14, 13, 18, 46, 32, 32, 40, 8])

    # ------------------------------------------------------------------
    # Sheet 6: Accounts
    # ------------------------------------------------------------------
    ws_acc = wb.create_sheet("Accounts")
    acc_headers = [
        "Role Label",
        "Privilege Rank",
        "Account Ref",
        "States Visited",
        "Actions Executed",
        "Restore Rate (%)",
        "Endpoints Found",
        "Master Coverage (%)",
        "Live IDs Harvested",
        "Stop Reason",
    ]
    ws_acc.append(acc_headers)
    _style_header_row(ws_acc, 1, len(acc_headers))

    for idx, run in enumerate(report.role_runs, start=1):
        ws_acc.append(
            [
                _excel_safe(run.role_label),
                run.privilege_rank,
                _excel_safe(run.account_ref),
                run.states_visited,
                run.actions_executed,
                run.budget_used.get("restore_rate_pct", 100.0),
                len(run.endpoints),
                report.role_coverage_pct.get(run.role_label, 0.0),
                len(run.live_ids),
                _excel_safe(run.stop_reason),
            ]
        )
        r_num = idx + 1
        for c_num in range(1, len(acc_headers) + 1):
            cell = ws_acc.cell(row=r_num, column=c_num)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(horizontal="center" if c_num != 3 and c_num != 10 else "left", vertical="center")

    ws_acc.freeze_panes = "A2"
    _apply_column_widths(ws_acc, [16, 14, 28, 15, 16, 16, 16, 20, 18, 28])

    _build_coverage_sheet(wb, report)
    _build_tag_audit_sheet(wb, report)

    wb.save(str(excel_path))
    return excel_path


def _append_rows(ws, headers: List[str], rows: List[List[Any]], widths: List[int], start_row: int = 1) -> int:
    for c, h in enumerate(headers, start=1):
        ws.cell(row=start_row, column=c, value=h)
    _style_header_row(ws, start_row, len(headers))
    r = start_row
    for row in rows:
        r += 1
        for c, v in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=_excel_safe(v))
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    _apply_column_widths(ws, widths)
    return r


def _build_coverage_sheet(wb: Workbook, report: ReconciliationReport) -> None:
    """Sheet 7: Coverage — per-role map coverage, coverage rounds, and every uncovered item with its reason."""
    ws = wb.create_sheet("Coverage")
    summary_rows = []
    round_rows = []
    uncovered_rows = []
    for run in report.role_runs:
        cov = run.coverage
        if cov is None:
            continue
        summary_rows.append(
            [run.role_label, cov.live_endpoints, cov.map_endpoints, cov.map_endpoints_reached,
             cov.map_coverage_pct, f"{cov.routes_visited}/{cov.routes_discovered}", len(cov.rounds), cov.stop_reason,
             cov.weaver_status, cov.weaver_new_endpoints, cov.weaver_llm_calls]
        )
        for rs in cov.rounds:
            round_rows.append([run.role_label, rs.round_index, rs.seeds, rs.new_endpoints, rs.total_endpoints, rs.note])
        for item in cov.uncovered:
            uncovered_rows.append([run.role_label, item.endpoint_key, item.source, item.reason])
        for item in cov.weaver_flagged:
            uncovered_rows.append([run.role_label, item.endpoint_key, "cần AI (pha 1 đánh dấu)", item.reason])

    r = _append_rows(
        ws,
        ["Role", "API gọi được (live)", "API trong bản đồ", "Bản đồ đã gọi tới", "Độ phủ bản đồ (%)",
         "Route đã mở / phát hiện", "Số vòng", "Lý do dừng", "Weaver (AI)", "API mới nhờ AI", "Lượt gọi LLM"],
        summary_rows,
        [16, 18, 18, 18, 18, 22, 10, 44],
    )
    r = _append_rows(ws, ["Role", "Vòng", "Seeds", "API mới", "Tổng API", "Ghi chú"], round_rows,
                     [16, 18, 18, 18, 18, 22, 10, 44], start_row=r + 2)
    _append_rows(ws, ["Role", "Chưa phủ (API / route)", "Nguồn", "Lý do"], uncovered_rows,
                 [16, 40, 22, 70, 18, 22, 10, 44], start_row=r + 2)
    ws.freeze_panes = "A2"


def _build_tag_audit_sheet(wb: Workbook, report: ReconciliationReport) -> None:
    """Sheet 8: Tag audit — both counters must be 0 (missing/wrong tag, session mix-up)."""
    ws = wb.create_sheet("Tag audit")
    ta = report.tag_audit
    if ta is None:
        ws.append(["Tag audit chưa chạy"])
        return
    summary = [
        ["Kết quả", "PASS" if ta.passed else "FAIL"],
        ["Request trong scope", ta.total_in_scope],
        ["Gắn tag đúng", ta.tagged_ok],
        ["Thiếu tag (phải = 0)", ta.missing_tag],
        ["Sai giá trị tag (phải = 0)", ta.wrong_tag],
        ["Lẫn phiên đăng nhập giữa role (phải = 0)", ta.session_mixups],
    ]
    for role, tags in ta.expected_tags.items():
        summary.append([f"Tag mong đợi — {role}", "; ".join(f"{k}: {v}" for k, v in tags.items())])
    r = _append_rows(ws, ["Chỉ số", "Giá trị"], summary, [40, 60])
    status_cell = ws.cell(row=2, column=2)
    status_cell.font = Font(bold=True, color="FFFFFF")
    status_cell.fill = PatternFill("solid", fgColor="2E7D32" if ta.passed else "C62828")
    _append_rows(
        ws,
        ["Request ID", "Role", "Method", "URL", "Lỗi", "Chi tiết"],
        [[i.request_id, i.role_label, i.method, i.url, i.issue, i.detail] for i in ta.issues[:5000]],
        [40, 60, 10, 50, 16, 50],
        start_row=r + 2,
    )

