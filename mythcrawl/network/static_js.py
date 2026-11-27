"""Background JS bundle & OpenAPI static endpoint discovery (ported from StaticJsScanner & SeedDiscoveryHelper)."""

from __future__ import annotations

import json
import re
from typing import Dict, List, Set, Tuple
from urllib.parse import urljoin, urlparse

import httpx

from mythcrawl.analysis.normalizer import normalize_path_template
from mythcrawl.config import CrawlerConfig
from mythcrawl.models import EndpointRecord, TriggerType

QUOTED_API_PATH_RE = re.compile(
    r"""["'`](/(?:api|rest|v[1-9]\d*|graphql|auth|admin|internal|services?)(?:/[a-zA-Z0-9_\-.:{}*]+|\$\{[^}`"'\r\n]{1,40}\})*)["'`]"""
)
GRAPHQL_OP_RE = re.compile(r"\b(query|mutation)\s+([A-Za-z_][A-Za-z0-9_]{2,48})\s*[({]")
STATIC_NOISE_RE = re.compile(
    r"\.(png|jpe?g|gif|svg|ico|webp|css|scss|less|woff2?|ttf|eot|map|mp4|mp3|pdf|js|mjs)$",
    re.IGNORECASE,
)
TEMPLATE_VAR_RE = re.compile(r"\$\{[^}]+\}")

OPENAPI_CANDIDATES = (
    "/openapi.json",
    "/swagger.json",
    "/v3/api-docs",
    "/api/openapi.json",
    "/api/swagger.json",
)


def _normalize_static_path(raw_path: str) -> str:
    cleaned = TEMPLATE_VAR_RE.sub("{id}", raw_path.strip())
    cleaned = re.sub(r":[a-zA-Z_][a-zA-Z0-9_]*", "{id}", cleaned)
    cleaned = re.sub(r"/{2,}", "/", cleaned)
    if len(cleaned) > 1 and cleaned.endswith("/"):
        cleaned = cleaned[:-1]
    return normalize_path_template(cleaned)


class StaticJsScanner:
    """Extracts hidden API endpoints from fetched .js bundles, inline scripts, and OpenAPI docs."""

    def __init__(self, config: CrawlerConfig) -> None:
        self.config = config
        self._scanned_urls: Set[str] = set()
        # endpoint_key -> (method, path_template, source_file, trigger_type, graphql_op)
        self._findings: Dict[str, Tuple[str, str, str, TriggerType, str | None]] = {}

    def scan_js_text(self, source_url: str, body_text: str) -> List[str]:
        if not body_text or source_url in self._scanned_urls:
            return []
        self._scanned_urls.add(source_url)
        text = body_text[:2_000_000]
        short_src = urlparse(source_url).path.rsplit("/", 1)[-1] or source_url
        added: List[str] = []

        for match in QUOTED_API_PATH_RE.finditer(text):
            raw_path = match.group(1)
            if STATIC_NOISE_RE.search(raw_path):
                continue
            path_tpl = _normalize_static_path(raw_path)
            if len(path_tpl) < 4 or path_tpl.count("/") > 10:
                continue
            key = f"GET {path_tpl}"
            if key not in self._findings:
                self._findings[key] = ("GET", path_tpl, short_src, TriggerType.GHOST_IN_JS, None)
                added.append(key)

        for match in GRAPHQL_OP_RE.finditer(text):
            op_name = match.group(2)
            key = f"GRAPHQL {op_name}"
            if key not in self._findings:
                self._findings[key] = ("GRAPHQL", f"/graphql#{op_name}", short_src, TriggerType.GHOST_IN_JS, op_name)
                added.append(key)

        return added

    async def probe_openapi_seeds(self, base_url: str) -> List[str]:
        added: List[str] = []
        async with httpx.AsyncClient(timeout=3.0, verify=False, follow_redirects=False) as client:
            for rel in OPENAPI_CANDIDATES:
                url = urljoin(base_url.rstrip("/") + "/", rel.lstrip("/"))
                if not self.config.is_host_in_scope(url):
                    continue
                try:
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        continue
                    data = resp.json()
                    paths = data.get("paths")
                    if not isinstance(paths, dict):
                        continue
                    for raw_path, methods_obj in paths.items():
                        if not isinstance(methods_obj, dict):
                            continue
                        path_tpl = _normalize_static_path(str(raw_path))
                        for m in methods_obj.keys():
                            ml = str(m).upper()
                            if ml not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                                continue
                            key = f"{ml} {path_tpl}"
                            if key not in self._findings:
                                self._findings[key] = (ml, path_tpl, rel, TriggerType.OPENAPI_SEED, None)
                                added.append(key)
                except (httpx.HTTPError, json.JSONDecodeError, ValueError):
                    continue
        return added

    def build_ghost_records(self, existing_keys: Set[str], role_label: str) -> List[EndpointRecord]:
        """Return EndpointRecords for static endpoints never observed via live UI traffic."""
        out: List[EndpointRecord] = []
        existing_paths = {k.split(" ", 1)[1] for k in existing_keys if " " in k}
        has_live_graphql = any(k.startswith("GRAPHQL ") for k in existing_keys)
        for key, (method, path_tpl, source_file, trig, gql_op) in self._findings.items():
            # Avoid duplicating an endpoint already seen under any real method if this was a heuristic GET guess
            if key in existing_keys:
                continue
            if trig == TriggerType.GHOST_IN_JS and path_tpl in existing_paths:
                continue
            if trig == TriggerType.GHOST_IN_JS and has_live_graphql and path_tpl.lower() == "/graphql":
                continue
            label = (
                f"[Ẩn trong JS - không có nút trên UI] (file: {source_file})"
                if trig == TriggerType.GHOST_IN_JS
                else f"[Phát hiện từ OpenAPI] ({source_file})"
            )
            sample_url = urljoin(self.config.target_url.rstrip("/") + "/", path_tpl.lstrip("/"))
            out.append(
                EndpointRecord(
                    endpoint_key=key,
                    method=method,
                    path_template=path_tpl,
                    sample_url=sample_url,
                    human_name=label,
                    all_human_names=[label],
                    page_url=self.config.target_url,
                    trigger_type=trig,
                    graphql_operation=gql_op,
                    hit_count=0,
                    discovered_by=role_label,
                    is_ghost_static=True,
                )
            )
        return out
