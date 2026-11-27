"""Reference-First Multi-Role Reconciliation & BFLA/BOLA Candidate Builder (Phase A8)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

from mythcrawl.models import (
    AuthzCandidate,
    EndpointRecord,
    EndpointRoleStatus,
    LiveIdRecord,
    ReconciliationReport,
    RoleAccessStatus,
    RoleRun,
)


def _classify_role_endpoint_status(ep: EndpointRecord) -> RoleAccessStatus:
    """Determine reached vs reached_but_denied for an endpoint observed in a role run."""
    if ep.is_ghost_static:
        return RoleAccessStatus.NOT_REACHED
    statuses = ep.http_statuses_seen
    has_2xx = any(200 <= s < 300 for s in statuses)
    has_denied = any(s in (401, 403) for s in statuses)
    if has_2xx or ep.virtual_mocked_any:
        return RoleAccessStatus.REACHED
    if has_denied:
        return RoleAccessStatus.REACHED_BUT_DENIED
    # Non-GET captured and aborted in read_only still proves UI reached it
    if ep.aborted_any:
        return RoleAccessStatus.REACHED
    return RoleAccessStatus.REACHED if ep.hit_count > 0 else RoleAccessStatus.NOT_REACHED


def reconcile_multi_role_runs(
    target_url: str,
    role_runs: List[RoleRun],
) -> ReconciliationReport:
    """Reconcile ordered RoleRuns (R0 Admin -> R1..Rn) without cross-role deduplication (Phase A8).

    Enforces the 3 mandatory rules:
      1. No cross-role dedup: each RoleRun keeps its own independent endpoint list.
      2. Master catalog only expands (union): lower-role exclusive endpoints are merged with `discovered_by`.
      3. Three explicit statuses per (endpoint, role): reached | reached_but_denied | not_reached.
    """
    ordered_runs = sorted(role_runs, key=lambda r: (r.privilege_rank, r.role_label.lower()))
    roles_order = [r.role_label for r in ordered_runs]

    # Step 1: Build union master_catalog starting with R0 (highest privilege)
    master_map: Dict[str, EndpointRecord] = {}
    role_endpoint_lookup: Dict[str, Dict[str, EndpointRecord]] = {}

    for run in ordered_runs:
        ep_dict: Dict[str, EndpointRecord] = {}
        for ep in run.endpoints:
            ep_dict[ep.endpoint_key] = ep
            if ep.endpoint_key not in master_map:
                master_map[ep.endpoint_key] = ep.model_copy(deep=True)
            else:
                master_ep = master_map[ep.endpoint_key]
                # If R0 only saw a static ghost but a lower role actually triggered it via UI, upgrade metadata
                if master_ep.is_ghost_static and not ep.is_ghost_static:
                    upgraded = ep.model_copy(deep=True)
                    upgraded.discovered_by = f"{master_ep.discovered_by} (static), {run.role_label} (UI)"
                    master_map[ep.endpoint_key] = upgraded
                else:
                    # Union schemas & names while preserving R0 primary reference
                    master_ep.query_param_keys = sorted(set(master_ep.query_param_keys) | set(ep.query_param_keys))
                    master_ep.body_schema_keys = sorted(set(master_ep.body_schema_keys) | set(ep.body_schema_keys))
                    for nm in ep.all_human_names:
                        if nm not in master_ep.all_human_names:
                            master_ep.all_human_names.append(nm)
        role_endpoint_lookup[run.role_label] = ep_dict

    master_catalog = sorted(
        master_map.values(),
        key=lambda e: (e.is_ghost_static, e.is_background_polling, e.path_template, e.method),
    )

    # Step 2: Assign 1 of 3 statuses for EVERY (master_endpoint, role)
    role_matrix: Dict[str, Dict[str, EndpointRoleStatus]] = {}
    reached_counts: Dict[str, int] = {r: 0 for r in roles_order}
    total_live_master = sum(1 for e in master_catalog if not e.is_ghost_static)

    for master_ep in master_catalog:
        key = master_ep.endpoint_key
        role_matrix[key] = {}
        for run in ordered_runs:
            role_lbl = run.role_label
            role_ep = role_endpoint_lookup[role_lbl].get(key)
            if role_ep is None:
                role_matrix[key][role_lbl] = EndpointRoleStatus(
                    endpoint_key=key,
                    role_label=role_lbl,
                    status=RoleAccessStatus.NOT_REACHED,
                    http_status_seen=[],
                    first_seen_state="",
                    sample_request_id="",
                    human_name="",
                )
            else:
                st = _classify_role_endpoint_status(role_ep)
                if st == RoleAccessStatus.REACHED:
                    reached_counts[role_lbl] += 1
                role_matrix[key][role_lbl] = EndpointRoleStatus(
                    endpoint_key=key,
                    role_label=role_lbl,
                    status=st,
                    http_status_seen=list(role_ep.http_statuses_seen),
                    first_seen_state=role_ep.source_state_ids[0] if role_ep.source_state_ids else "",
                    sample_request_id=role_ep.sample_request_id,
                    human_name=role_ep.human_name,
                )

    coverage_pct: Dict[str, float] = {}
    denom = max(1, total_live_master)
    for role_lbl in roles_order:
        coverage_pct[role_lbl] = round(100.0 * reached_counts[role_lbl] / denom, 1)

    # Step 3: Build BFLA candidates (higher_role reached AND lower_role not_reached)
    bfla_candidates: List[AuthzCandidate] = []
    bola_candidates: List[AuthzCandidate] = []

    live_ids_by_role: Dict[str, List[LiveIdRecord]] = {r.role_label: r.live_ids for r in ordered_runs}

    for master_ep in master_catalog:
        if master_ep.is_background_polling or master_ep.is_ghost_static:
            continue
        key = master_ep.endpoint_key
        statuses_by_role = role_matrix[key]

        for idx_hi, run_hi in enumerate(ordered_runs):
            st_hi = statuses_by_role[run_hi.role_label]
            if st_hi.status != RoleAccessStatus.REACHED:
                continue
            for run_lo in ordered_runs[idx_hi + 1 :]:
                st_lo = statuses_by_role[run_lo.role_label]
                # Vertical BFLA candidate: higher privilege reached, lower privilege never reached via UI
                if run_hi.privilege_rank < run_lo.privilege_rank and st_lo.status == RoleAccessStatus.NOT_REACHED:
                    bfla_candidates.append(
                        AuthzCandidate(
                            candidate_type="BFLA",
                            endpoint_key=key,
                            method=master_ep.method,
                            path_template=master_ep.path_template,
                            human_name=st_hi.human_name or master_ep.human_name,
                            higher_role=run_hi.role_label,
                            lower_role=run_lo.role_label,
                            higher_role_status=st_hi.status.value,
                            lower_role_status=st_lo.status.value,
                            sample_request_id=st_hi.sample_request_id or master_ep.sample_request_id,
                            sample_url=master_ep.sample_url,
                        )
                    )

                # Horizontal/Object BOLA candidate: parameterized `{id}` endpoint reached by both roles
                if "{id}" in master_ep.path_template and st_lo.status == RoleAccessStatus.REACHED:
                    owner_ids = [
                        f"{lid.resource_hint}={lid.id_value}"
                        for lid in live_ids_by_role.get(run_hi.role_label, [])[:5]
                    ]
                    bola_candidates.append(
                        AuthzCandidate(
                            candidate_type="BOLA",
                            endpoint_key=key,
                            method=master_ep.method,
                            path_template=master_ep.path_template,
                            human_name=st_lo.human_name or master_ep.human_name,
                            higher_role=run_hi.role_label,
                            lower_role=run_lo.role_label,
                            higher_role_status=st_hi.status.value,
                            lower_role_status=st_lo.status.value,
                            sample_request_id=st_hi.sample_request_id or master_ep.sample_request_id,
                            sample_url=master_ep.sample_url,
                            owner_live_ids=owner_ids,
                            note=(
                                f"Endpoint có tham số {{id}} và cả '{run_hi.role_label}' lẫn '{run_lo.role_label}' "
                                "đều truy cập được; cần replay kiểm tra cô lập đối tượng (BOLA/IDOR)."
                            ),
                        )
                    )

    return ReconciliationReport(
        target_url=target_url,
        roles_order=roles_order,
        master_catalog=master_catalog,
        role_matrix=role_matrix,
        role_coverage_pct=coverage_pct,
        bfla_candidates=bfla_candidates,
        bola_candidates=bola_candidates,
        role_runs=ordered_runs,
    )


def save_reconciliation_artifacts(report: ReconciliationReport, output_dir: Path) -> Dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths: Dict[str, Path] = {}

    master_path = output_dir / "master_catalog.json"
    master_path.write_text(
        json.dumps([e.model_dump() for e in report.master_catalog], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    paths["master_catalog"] = master_path

    matrix_path = output_dir / "role_matrix.json"
    matrix_dump = {
        "target_url": report.target_url,
        "generated_at": report.generated_at,
        "roles_order": report.roles_order,
        "role_coverage_pct": report.role_coverage_pct,
        "boundary_disclaimer": report.boundary_disclaimer,
        "matrix": {
            ep_key: {role: st.model_dump() for role, st in role_map.items()}
            for ep_key, role_map in report.role_matrix.items()
        },
    }
    matrix_path.write_text(json.dumps(matrix_dump, indent=2, ensure_ascii=False), encoding="utf-8")
    paths["role_matrix"] = matrix_path

    candidates_path = output_dir / "authz_candidates.json"
    candidates_dump = {
        "boundary_disclaimer": report.boundary_disclaimer,
        "bfla_candidates": [c.model_dump() for c in report.bfla_candidates],
        "bola_candidates": [c.model_dump() for c in report.bola_candidates],
    }
    candidates_path.write_text(json.dumps(candidates_dump, indent=2, ensure_ascii=False), encoding="utf-8")
    paths["authz_candidates"] = candidates_path

    for run in report.role_runs:
        role_path = output_dir / f"role_endpoints_{run.role_label}.json"
        role_path.write_text(run.model_dump_json(indent=2), encoding="utf-8")
        paths[f"role_{run.role_label}"] = role_path

    return paths
