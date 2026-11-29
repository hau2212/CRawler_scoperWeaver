"""Endpoint path normalization, GraphQL operation keying, and single-role merging (Phase A7)."""

from __future__ import annotations

import json
import re
from typing import Dict, List, Optional, Set, Tuple

from mythcrawl.models import CapturedRequest, EndpointRecord, TriggerType

NUMERIC_RE = re.compile(r"^\d+$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
OBJECTID_HEX_RE = re.compile(r"^[0-9a-f]{16,}$", re.IGNORECASE)
BASE64_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{20,}$")
GQL_QUERY_OP_RE = re.compile(r"\b(?:query|mutation|subscription)\s+([A-Za-z_][A-Za-z0-9_]{1,64})\b")


def is_id_like_segment(seg: str) -> bool:
    if not seg:
        return False
    if NUMERIC_RE.match(seg) or UUID_RE.match(seg) or OBJECTID_HEX_RE.match(seg):
        return True
    if BASE64_ID_RE.match(seg) and any(c.isdigit() for c in seg) and any(c.isalpha() for c in seg):
        return True
    return False


def normalize_path_template(raw_path: str) -> str:
    """Replace numeric / UUID / ObjectId / long base64-token path segments with `{id}` (A7)."""
    cleaned = (raw_path or "/").strip()
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    out_parts: List[str] = []
    for seg in cleaned.split("/"):
        if not seg:
            continue
        out_parts.append("{id}" if is_id_like_segment(seg) else seg)
    return "/" + "/".join(out_parts)


def extract_graphql_operation(url: str, request_body: str) -> Optional[str]:
    """Identify GraphQL operationName when hitting a GraphQL endpoint (A7)."""
    if "graphql" not in url.lower():
        return None
    if not request_body:
        return "anonymous"
    try:
        parsed = json.loads(request_body)
        if isinstance(parsed, dict):
            op = parsed.get("operationName")
            if isinstance(op, str) and op.strip():
                return op.strip()
            query_str = parsed.get("query")
            if isinstance(query_str, str):
                m = GQL_QUERY_OP_RE.search(query_str)
                if m:
                    return m.group(1)
    except Exception:
        pass
    m = GQL_QUERY_OP_RE.search(request_body)
    return m.group(1) if m else "anonymous"


def build_endpoint_key(method: str, path_template: str, graphql_op: Optional[str] = None) -> str:
    """Method-aware endpoint key (`GET /api/Products/{id}` != `PUT /api/Products/{id}`)."""
    if graphql_op:
        return f"GRAPHQL {graphql_op}"
    return f"{method.upper()} {path_template}"


def _extract_body_keys(raw_body: str) -> Set[str]:
    keys: Set[str] = set()
    if not raw_body:
        return keys
    try:
        parsed = json.loads(raw_body)
        if isinstance(parsed, dict):
            for k in parsed.keys():
                keys.add(str(k))
    except Exception:
        # Fallback for url-encoded forms: a=1&b=2
        if "=" in raw_body and "<" not in raw_body[:20]:
            for part in raw_body.split("&"):
                if "=" in part:
                    k = part.split("=", 1)[0].strip()
                    if k and len(k) <= 48:
                        keys.add(k)
    return keys


def _score_human_name(rec: CapturedRequest) -> Tuple[int, int, int]:
    """Lower tuple score = clearer, more reproducible primary UI Name for the Excel `APIs` sheet."""
    name = (rec.human_action_name or "").strip()
    is_bg = 1 if rec.trigger_type == TriggerType.BACKGROUND_POLLING else 0
    # Prefer real button/form interactions over generic fallback names; prefer non-empty quoted labels
    has_label_quote = 0 if ('"' in name or rec.trigger_type == TriggerType.PAGE_LOAD) else 1
    depth = name.count(">")
    return (is_bg, has_label_quote, depth * 100 + len(name))


def merge_role_requests(records: List[CapturedRequest], role_label: str) -> List[EndpointRecord]:
    """Deduplicate captured requests strictly WITHIN a single role run (never across roles!)."""
    grouped: Dict[str, List[CapturedRequest]] = {}
    for rec in records:
        key = rec.endpoint_key or build_endpoint_key(rec.method, rec.path_template, rec.graphql_operation)
        grouped.setdefault(key, []).append(rec)

    endpoints: List[EndpointRecord] = []
    for key, reqs in grouped.items():
        is_bg_endpoint = any(r.trigger_type == TriggerType.BACKGROUND_POLLING for r in reqs)
        # Pick the clearest & shortest human-reproducible trigger as representative
        if is_bg_endpoint:
            best = next(r for r in reqs if r.trigger_type == TriggerType.BACKGROUND_POLLING)
        else:
            best = min(reqs, key=_score_human_name)

        query_keys: Set[str] = set()
        body_keys: Set[str] = set()
        statuses: Set[int] = set()
        state_ids: List[str] = []
        all_names: List[str] = []
        seen_names: Set[str] = set()
        aborted_any = False
        virtual_any = False
        best_form_summary = (
            best.form_data_summary
            if (not is_bg_endpoint and best.trigger_type in (TriggerType.SUBMIT, TriggerType.SEARCH))
            else ""
        )
        best_screenshot = "" if is_bg_endpoint else best.screenshot_path

        for r in reqs:
            query_keys.update(r.query_params.keys())
            body_keys.update(_extract_body_keys(r.request_body))
            if r.status_code is not None:
                statuses.add(r.status_code)
            if r.source_state_id and r.source_state_id not in state_ids:
                state_ids.append(r.source_state_id)
            if r.human_action_name and r.human_action_name not in seen_names:
                seen_names.add(r.human_action_name)
                all_names.append(r.human_action_name)
            if r.aborted:
                aborted_any = True
            if r.virtual_200_mocked:
                virtual_any = True
            if not is_bg_endpoint and not best_screenshot and r.screenshot_path:
                best_screenshot = r.screenshot_path

        endpoints.append(
            EndpointRecord(
                endpoint_key=key,
                method=best.method,
                path_template=best.path_template,
                sample_url=best.url,
                sample_request_id=best.request_id,
                human_name=best.human_action_name,
                all_human_names=all_names,
                page_url=best.source_page_url,
                form_data_summary=best_form_summary,
                trigger_type=TriggerType.BACKGROUND_POLLING if is_bg_endpoint else best.trigger_type,
                query_param_keys=sorted(query_keys),
                body_schema_keys=sorted(body_keys),
                sample_body=best.request_body[:1024],
                content_type=best.content_type,
                auth_type=best.auth_type,
                graphql_operation=best.graphql_operation,
                http_statuses_seen=sorted(statuses),
                hit_count=len(reqs),
                aborted_any=aborted_any,
                virtual_mocked_any=virtual_any,
                discovered_by=role_label,
                screenshot_path=best_screenshot,
                source_state_ids=state_ids,
                is_background_polling=is_bg_endpoint,
                found_in_phase="algorithm" if any(r.phase == "algorithm" for r in reqs) else "weaver",
            )
        )

    # Sort deterministically: live UI endpoints first, background polling & static ghosts last
    endpoints.sort(key=lambda e: (e.is_ghost_static, e.is_background_polling, e.path_template, e.method))
    return endpoints
