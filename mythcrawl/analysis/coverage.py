"""Coverage report: how much of the static map (JS + OpenAPI + router routes) each role actually reached."""

from __future__ import annotations

from typing import List, Optional, Set

from mythcrawl.engine.state_manager import normalize_url
from mythcrawl.models import EndpointRecord, RoleCoverage, RoundStat, UncoveredItem
from mythcrawl.network.safety import is_destructive_get_url
from mythcrawl.network.static_js import StaticJsScanner


def _uncovered_reason(ep: EndpointRecord, probe_enabled: bool, probed: Set[str]) -> str:
    if ep.method not in ("GET", "GRAPHQL"):
        return "API ghi dữ liệu chỉ thấy trong bản đồ; không có nút trên UI dẫn tới, không tự gọi để tránh đổi dữ liệu"
    if ep.method == "GRAPHQL":
        return "Operation GraphQL chỉ thấy trong JS; chưa có UI nào gửi"
    if "{" in ep.path_template:
        return "Đường dẫn có tham số {id}; cần id thật nên chưa gọi thử"
    if is_destructive_get_url(ep.path_template):
        return "Đường dẫn mang tính phá hủy; không gọi thử"
    if ep.endpoint_key in probed:
        return "Đã gọi thử nhưng không ghi nhận được response (bị chặn / lỗi mạng)"
    if not probe_enabled:
        return "Không có trang/nút nào trên UI dẫn tới; bật coverage.probe_ghost_get để gọi thử"
    return "Chưa gọi tới (hết ngân sách hoặc vượt giới hạn số lần gọi thử)"


def build_role_coverage(
    role_label: str,
    live_endpoints: List[EndpointRecord],
    ghost_endpoints: List[EndpointRecord],
    scanner: Optional[StaticJsScanner],
    rounds: List[RoundStat],
    visited_url_norms: Set[str],
    stop_reason: str,
    probe_enabled: bool,
    probed_keys: Set[str],
    weaver_summary: Optional[dict] = None,
    weaver_flagged: Optional[List[UncoveredItem]] = None,
) -> RoleCoverage:
    live_api = [e for e in live_endpoints if not e.is_ghost_static and not e.is_background_polling]
    map_keys = scanner.map_keys() if scanner else set()
    map_total = len(map_keys)
    remaining = len(ghost_endpoints)
    reached = max(0, map_total - remaining)

    routes = sorted(scanner.routes) if scanner else []
    routes_visited = sum(1 for r in routes if normalize_url(r) in visited_url_norms)

    uncovered = [
        UncoveredItem(
            endpoint_key=g.endpoint_key,
            source=scanner.finding_source(g.endpoint_key) if scanner else "",
            reason=_uncovered_reason(g, probe_enabled, probed_keys),
        )
        for g in ghost_endpoints
    ]
    for r in routes:
        if normalize_url(r) not in visited_url_norms:
            uncovered.append(
                UncoveredItem(endpoint_key=f"ROUTE {r}", source=f"js:{scanner.routes[r]}" if scanner else "",
                              reason="Route trong JS không mở ra màn hình mới (trùng màn hình đã crawl / bị chuyển hướng)")
            )

    return RoleCoverage(
        role_label=role_label,
        live_endpoints=len(live_api),
        map_endpoints=map_total,
        map_endpoints_reached=reached,
        map_coverage_pct=round(100.0 * reached / map_total, 1) if map_total else 100.0,
        routes_discovered=len(routes),
        routes_visited=routes_visited,
        rounds=list(rounds),
        stop_reason=stop_reason,
        uncovered=uncovered,
        weaver_status=str((weaver_summary or {}).get("status", "")),
        weaver_targets=int((weaver_summary or {}).get("targets", 0)),
        weaver_new_endpoints=int((weaver_summary or {}).get("new_endpoints", 0)),
        weaver_llm_calls=int((weaver_summary or {}).get("llm_calls", 0)),
        weaver_flagged=list(weaver_flagged or []),
    )
