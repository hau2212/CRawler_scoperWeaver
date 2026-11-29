"""Core Pydantic data models for MythCrawl (Phase A0 + Multi-Role + Human UI Trail)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RoleAccessStatus(str, Enum):
    REACHED = "reached"
    REACHED_BUT_DENIED = "reached_but_denied"
    NOT_REACHED = "not_reached"


class TriggerType(str, Enum):
    CLICK = "click"
    SUBMIT = "submit"
    PAGE_LOAD = "page_load"
    SEARCH = "search"
    SELECT = "select"
    SCROLL = "scroll"
    BACKGROUND_POLLING = "background_polling"
    GHOST_IN_JS = "ghost_in_js"
    GHOST_PROBE = "ghost_probe"
    ROUTE_SEED = "route_seed"
    AGENT_REQUEST = "agent_request"
    OPENAPI_SEED = "openapi_seed"


class DangerDecision(str, Enum):
    SAFE = "safe"
    DANGEROUS = "dangerous"
    UNKNOWN = "unknown"


class BoundingBox(BaseModel):
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0


class ElementInfo(BaseModel):
    """Normalized interactive element extracted by dom_sensor.js (Phase A2)."""

    signature: str
    dom_path: str = ""
    css_selector: str = ""
    shadow_selectors: List[str] = Field(default_factory=list)
    frame_path: str = ""
    tag: str = ""
    role: str = ""
    kind: str = "button"
    label: str = ""
    is_icon_only: bool = False
    aria_label: str = ""
    title: str = ""
    href: str = ""
    input_type: str = ""
    ui_regions: List[str] = Field(default_factory=list)
    page_title_label: str = ""
    row_context: str = ""
    bbox: BoundingBox = Field(default_factory=BoundingBox)
    sort_key: List[int] = Field(default_factory=lambda: [0, 0])
    is_dropdown_trigger: bool = False
    is_tab: bool = False
    is_modal_close: bool = False
    is_in_modal: bool = False
    is_table_row_action: bool = False
    table_key: str = ""
    row_index: int = -1
    is_pagination: bool = False
    form_fields: List[Dict[str, Any]] = Field(default_factory=list)

    def display_step(self) -> str:
        """Human-readable action step such as `button "Save"` or `row 1 button "Edit"`."""
        prefix = f"{self.row_context} " if self.row_context else ""
        clean_label = self.label.strip()
        if clean_label:
            return f'{prefix}{self.kind} "{clean_label}"'
        return f"{prefix}{self.kind}"


class ActionStep(BaseModel):
    """Single reproducible UI step with both machine locator and human label."""

    step_index: int = 0
    page_url: str = ""
    page_title_label: str = ""
    element_signature: str = ""
    css_selector: str = ""
    shadow_selectors: List[str] = Field(default_factory=list)
    kind: str = "button"
    label: str = ""
    ui_regions: List[str] = Field(default_factory=list)
    row_context: str = ""
    input_summary: str = ""
    human_step: str = ""

    def format_human_step(self) -> str:
        if self.human_step:
            return self.human_step
        parts: List[str] = []
        for reg in self.ui_regions:
            if reg and reg not in parts:
                parts.append(reg)
        prefix = f"{self.row_context} " if self.row_context else ""
        if self.label:
            parts.append(f'{prefix}{self.kind} "{self.label}"')
        else:
            parts.append(f"{prefix}{self.kind}")
        return " > ".join(parts)


class State(BaseModel):
    """Application UI state uniquely identified by hash(url_norm + dom_hash)."""

    id: str
    url: str
    url_norm: str
    page_title_label: str = ""
    dom_hash: str
    depth: int = 0
    parent_state_id: Optional[str] = None
    click_path: List[ActionStep] = Field(default_factory=list)
    element_signatures: List[str] = Field(default_factory=list)
    has_modal: bool = False
    discovered_at: str = Field(default_factory=utc_now_iso)


class CapturedRequest(BaseModel):
    """Raw network request captured during a role run (Phase A5)."""

    request_id: str
    role_label: str
    timestamp: str = Field(default_factory=utc_now_iso)
    method: str
    url: str
    path_template: str = ""
    endpoint_key: str = ""
    query_params: Dict[str, List[str]] = Field(default_factory=dict)
    request_headers: Dict[str, str] = Field(default_factory=dict)
    request_body: str = ""
    content_type: str = ""
    auth_type: str = "none"
    resource_type: str = "fetch"
    status_code: Optional[int] = None
    response_content_type: str = ""
    response_body_preview: str = ""
    aborted: bool = False
    virtual_200_mocked: bool = False
    graphql_operation: Optional[str] = None
    source_state_id: str = ""
    source_page_url: str = ""
    source_element_signature: str = ""
    trigger_type: TriggerType = TriggerType.CLICK
    human_action_name: str = ""
    action_trail: List[str] = Field(default_factory=list)
    form_data_summary: str = ""
    screenshot_path: str = ""
    # Tag headers actually stamped by the route guard (source of truth for the tag audit)
    applied_tags: Dict[str, str] = Field(default_factory=dict)
    # Short hash of the session material (cookie / authorization) actually sent; used to detect session mix-ups
    session_fingerprint: str = ""
    crawl_round: int = 1
    phase: str = "algorithm"  # "algorithm" | "weaver"


class LiveIdRecord(BaseModel):
    """Object ID harvested from API responses, tagged with its owner role (for BOLA/IDOR + replay)."""

    resource_hint: str
    id_value: str
    owner_role: str
    source_endpoint_key: str
    field_name: str = "id"


class EndpointRecord(BaseModel):
    """Deduplicated endpoint within a single role run OR inside master_catalog."""

    endpoint_key: str  # e.g. "GET /api/products/{id}" or "GRAPHQL getOrders"
    method: str
    path_template: str
    sample_url: str
    sample_request_id: str = ""
    human_name: str = ""  # Primary shortest & clearest human-readable UI path: "/ > home > button \"A\""
    all_human_names: List[str] = Field(default_factory=list)
    page_url: str = ""
    form_data_summary: str = ""
    trigger_type: TriggerType = TriggerType.CLICK
    query_param_keys: List[str] = Field(default_factory=list)
    body_schema_keys: List[str] = Field(default_factory=list)
    sample_body: str = ""
    content_type: str = ""
    auth_type: str = "none"
    graphql_operation: Optional[str] = None
    http_statuses_seen: List[int] = Field(default_factory=list)
    hit_count: int = 1
    aborted_any: bool = False
    virtual_mocked_any: bool = False
    discovered_by: str = ""
    screenshot_path: str = ""
    source_state_ids: List[str] = Field(default_factory=list)
    is_background_polling: bool = False
    is_ghost_static: bool = False
    # Which pipeline phase first reached it: "algorithm" (deterministic) or "weaver" (AI); "" for map-only ghosts
    found_in_phase: str = ""


class RoleRun(BaseModel):
    """Complete execution artifact for a single role pass."""

    role_label: str
    privilege_rank: int
    account_ref: str = ""
    started_at: str = Field(default_factory=utc_now_iso)
    finished_at: str = ""
    stop_reason: str = "completed"
    budget_used: Dict[str, Any] = Field(default_factory=dict)
    states_visited: int = 0
    actions_executed: int = 0
    restore_attempts: int = 0
    restore_successes: int = 0
    endpoints: List[EndpointRecord] = Field(default_factory=list)
    raw_requests_count: int = 0
    ghost_endpoints_count: int = 0
    live_ids: List[LiveIdRecord] = Field(default_factory=list)
    unexplored_notes: List[str] = Field(default_factory=list)
    coverage: "RoleCoverage | None" = None


class UncoveredItem(BaseModel):
    endpoint_key: str
    source: str = ""
    reason: str = ""


class RoundStat(BaseModel):
    round_index: int
    seeds: int = 0
    new_endpoints: int = 0
    total_endpoints: int = 0
    note: str = ""


class RoleCoverage(BaseModel):
    """How much of the static map (JS bundles + OpenAPI + router routes) was actually reached."""

    role_label: str
    live_endpoints: int = 0
    map_endpoints: int = 0
    map_endpoints_reached: int = 0
    map_coverage_pct: float = 0.0
    routes_discovered: int = 0
    routes_visited: int = 0
    rounds: List[RoundStat] = Field(default_factory=list)
    stop_reason: str = ""
    uncovered: List[UncoveredItem] = Field(default_factory=list)
    # Phase 2 (Weaver / AI)
    weaver_status: str = ""
    weaver_targets: int = 0
    weaver_new_endpoints: int = 0
    weaver_llm_calls: int = 0
    weaver_flagged: List[UncoveredItem] = Field(default_factory=list)


class TagIssue(BaseModel):
    request_id: str
    role_label: str
    method: str
    url: str
    issue: str  # "missing" | "wrong_value" | "session_mixup"
    detail: str = ""


class TagAuditReport(BaseModel):
    total_in_scope: int = 0
    tagged_ok: int = 0
    missing_tag: int = 0
    wrong_tag: int = 0
    session_mixups: int = 0
    passed: bool = True
    expected_tags: Dict[str, Dict[str, str]] = Field(default_factory=dict)
    issues: List[TagIssue] = Field(default_factory=list)


class EndpointRoleStatus(BaseModel):
    """Reconciled status of a master endpoint for a specific role."""

    endpoint_key: str
    role_label: str
    status: RoleAccessStatus
    http_status_seen: List[int] = Field(default_factory=list)
    first_seen_state: str = ""
    sample_request_id: str = ""
    human_name: str = ""


class AuthzCandidate(BaseModel):
    """Candidate endpoint for downstream Authorization verification (BFLA or BOLA)."""

    candidate_type: str  # "BFLA" or "BOLA"
    endpoint_key: str
    method: str
    path_template: str
    human_name: str
    higher_role: str
    lower_role: str
    higher_role_status: str
    lower_role_status: str
    sample_request_id: str
    sample_url: str
    owner_live_ids: List[str] = Field(default_factory=list)
    note: str = (
        "UI của role thấp không dẫn tới endpoint này; cần bước kiểm chứng phân quyền "
        "(authz replay) để xác định backend có chặn thực sự hay không."
    )


class ReconciliationReport(BaseModel):
    """Combined multi-role master catalog, role matrix, and authz candidates."""

    target_url: str
    generated_at: str = Field(default_factory=utc_now_iso)
    roles_order: List[str] = Field(default_factory=list)
    master_catalog: List[EndpointRecord] = Field(default_factory=list)
    role_matrix: Dict[str, Dict[str, EndpointRoleStatus]] = Field(default_factory=dict)
    role_coverage_pct: Dict[str, float] = Field(default_factory=dict)
    bfla_candidates: List[AuthzCandidate] = Field(default_factory=list)
    bola_candidates: List[AuthzCandidate] = Field(default_factory=list)
    role_runs: List[RoleRun] = Field(default_factory=list)
    tag_audit: TagAuditReport | None = None
    boundary_disclaimer: str = (
        "Ranh giới trách nhiệm: Trạng thái 'not_reached' chỉ kết luận giao diện (UI) của role đó "
        "không dẫn tới endpoint. Việc backend có thực sự chặn truy cập trái phép hay không thuộc "
        "trách nhiệm xác minh của bước AuthZ Replay / ScopeWeaver Verifier."
    )


RoleRun.model_rebuild()
