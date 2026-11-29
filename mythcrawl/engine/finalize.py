"""Turn one role's raw capture (+ optional engine state) into a RoleRun with endpoints and coverage."""

from __future__ import annotations

from typing import Optional

from mythcrawl.analysis.coverage import build_role_coverage
from mythcrawl.analysis.normalizer import merge_role_requests
from mythcrawl.config import CrawlerConfig, RoleConfig
from mythcrawl.models import RoleRun, UncoveredItem
from mythcrawl.network.capture import NetworkCaptureManager
from mythcrawl.network.static_js import StaticJsScanner


def finalize_role_run(
    config: CrawlerConfig,
    role: RoleConfig,
    capture: NetworkCaptureManager,
    static_scanner: Optional[StaticJsScanner],
    run_rec: Optional[RoleRun],
    engine=None,
) -> RoleRun:
    """Merge requests, add map-only ghosts, compute coverage. `engine` (TraversalEngine) is optional so that
    roles driven only by agent actions still get a report."""
    if run_rec is None:
        run_rec = RoleRun(role_label=role.label, privilege_rank=role.privilege_rank, account_ref=role.account_ref,
                          stop_reason="agent_actions_only", raw_requests_count=len(capture.records),
                          live_ids=capture.get_live_ids())
    merged_eps = merge_role_requests(capture.records, role_label=role.label)
    ghosts = []
    if static_scanner and config.enable_static_js_scan:
        live_keys = {e.endpoint_key for e in merged_eps}
        ghosts = static_scanner.build_ghost_records(live_keys, role_label=role.label)
        run_rec.ghost_endpoints_count = len(ghosts)
        merged_eps.extend(ghosts)
    run_rec.coverage = build_role_coverage(
        role_label=role.label,
        live_endpoints=merged_eps,
        ghost_endpoints=ghosts,
        scanner=static_scanner,
        rounds=engine.coverage_rounds if engine else [],
        visited_url_norms=engine.visited_url_norms() if engine else set(),
        stop_reason=(engine.coverage_stop_reason if engine else "") or run_rec.stop_reason,
        probe_enabled=config.coverage.probe_ghost_get,
        probed_keys=engine._probed_keys if engine else set(),
        weaver_summary=engine.weaver_summary if engine else None,
        weaver_flagged=[
            UncoveredItem(endpoint_key=f"{st.url_norm} :: {label}", source="phase1", reason=reason)
            for (st, label, reason) in engine.ai_targets.values()
        ] if engine else [],
    )
    run_rec.endpoints = merged_eps
    run_rec.raw_requests_count = len(capture.records)
    return run_rec
