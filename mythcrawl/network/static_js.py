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
from mythcrawl.network.js_calls import extract_api_calls

QUOTED_API_PATH_RE = re.compile(
    r"""["'`](/(?:api|rest|v[1-9]\d*|graphql|auth|admin|internal|services?)(?:/[a-zA-Z0-9_\-.:{}*]+|\$\{[^}`"'\r\n]{1,40}\})*)["'`]"""
)
GRAPHQL_OP_RE = re.compile(r"\b(query|mutation)\s+([A-Za-z_][A-Za-z0-9_]{2,48})\s*[({]")
STATIC_NOISE_RE = re.compile(
    r"\.(png|jpe?g|gif|svg|ico|webp|css|scss|less|woff2?|ttf|eot|map|mp4|mp3|pdf|js|mjs)$",
    re.IGNORECASE,
)
TEMPLATE_VAR_RE = re.compile(r"\$\{[^}]+\}")
# Frontend routes: hash links ("#/reports/monthly") and router configs ({ path: "/orders" })
HASH_ROUTE_RE = re.compile(r"""["'`](#!?/[A-Za-z0-9_\-./]*)["'`?]""")
ROUTER_PATH_RE = re.compile(r"""\bpath\s*:\s*["'`](/[A-Za-z0-9_\-./:]*)["'`]""")
# Absolute in-scope API URLs ("https://api.example.com/v1/orders")
ABSOLUTE_API_URL_RE = re.compile(r"""["'`](https?://[A-Za-z0-9.\-]+(?::\d+)?)(/[A-Za-z0-9_\-./{}:]+)["'`]""")
ROUTE_SKIP_RE = re.compile(r"(login|logout|signout|sign-out|register|signup|reset|forgot)", re.IGNORECASE)

SOURCE_MAP_RE = re.compile(r"//[#@]\s*sourceMappingURL=(\S+)")


def _decode_data_uri(ref: str) -> str:
    import base64
    from urllib.parse import unquote

    head, _, data = ref.partition(",")
    try:
        return base64.b64decode(data).decode("utf-8", "replace") if ";base64" in head else unquote(data)
    except Exception:
        return ""


OPENAPI_CANDIDATES = (
    "/openapi.json",
    "/swagger.json",
    "/v3/api-docs",
    "/v2/api-docs",
    "/api-docs",
    "/api/openapi.json",
    "/api/swagger.json",
    "/api/v1/openapi.json",
    "/api/docs/swagger.json",
    "/swagger/v1/swagger.json",
    "/openapi/v1.json",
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
        # Discovered frontend routes (absolute URLs) -> source file
        self.routes: Dict[str, str] = {}
        # endpoint_key -> absolute sample URL for findings living on another in-scope host
        self._absolute_urls: Dict[str, str] = {}
        # path template -> methods seen at real call sites (http.post(url) ...). A bare "/api/x" literal is only a
        # GET *guess*; once a call site tells the real method, the guess is dropped.
        self._call_methods: Dict[str, Set[str]] = {}
        # source maps referenced by scanned bundles, fetched later through the role (see fetch_source_maps)
        self.pending_source_maps: List[str] = []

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

        for match in ABSOLUTE_API_URL_RE.finditer(text):
            origin, raw_path = match.group(1), match.group(2)
            if not self.config.is_host_in_scope(origin + "/") or STATIC_NOISE_RE.search(raw_path):
                continue
            if not re.match(r"^/(api|rest|v[1-9]\d*|graphql|auth|admin|internal|services?)(/|$)", raw_path):
                continue
            path_tpl = _normalize_static_path(raw_path)
            key = f"GET {path_tpl}"
            if key not in self._findings:
                self._findings[key] = ("GET", path_tpl, short_src, TriggerType.GHOST_IN_JS, None)
                self._absolute_urls[key] = origin + path_tpl
                added.append(key)

        added += self._scan_call_sites(text, short_src)
        self._note_source_map(source_url, text)
        self._collect_routes(text, short_src)

        for match in GRAPHQL_OP_RE.finditer(text):
            op_name = match.group(2)
            key = f"GRAPHQL {op_name}"
            if key not in self._findings:
                self._findings[key] = ("GRAPHQL", f"/graphql#{op_name}", short_src, TriggerType.GHOST_IN_JS, op_name)
                added.append(key)

        return added

    def _scan_call_sites(self, text: str, short_src: str) -> List[str]:
        added: List[str] = []
        for call in extract_api_calls(text):
            if call.absolute_origin and not self.config.is_host_in_scope(call.absolute_origin + "/"):
                continue
            path_tpl = _normalize_static_path(call.path)
            if len(path_tpl) < 2 or path_tpl.count("/") > 10:
                continue
            self._call_methods.setdefault(path_tpl, set()).add(call.method)
            key = f"{call.method} {path_tpl}"
            if key not in self._findings:
                self._findings[key] = (call.method, path_tpl, short_src, TriggerType.GHOST_IN_JS, None)
                if call.absolute_origin:
                    self._absolute_urls[key] = call.absolute_origin + path_tpl
                added.append(key)
        return added

    def _note_source_map(self, source_url: str, text: str) -> None:
        m = SOURCE_MAP_RE.search(text[-4000:])
        if not m:
            return
        ref = m.group(1).strip()
        if ref.startswith("data:"):
            self.scan_source_map(source_url + ".inline.map", _decode_data_uri(ref))
            return
        url = urljoin(source_url, ref)
        if url not in self.pending_source_maps and url not in self._scanned_urls:
            self.pending_source_maps.append(url)

    def scan_source_map(self, map_url: str, raw: str) -> List[str]:
        """Original sources (sourcesContent) of a source map: application code, not the minified bundle."""
        if map_url in self._scanned_urls or not raw:
            return []
        self._scanned_urls.add(map_url)
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return []
        added: List[str] = []
        for name, content in zip(data.get("sources") or [], data.get("sourcesContent") or []):
            if not content or "node_modules" in str(name) or "webpack/runtime" in str(name):
                continue
            added += self.scan_js_text(f"{map_url}#{name}", content)
        return added

    async def fetch_source_maps(self, fetch_text) -> List[str]:
        """Fetch pending maps with `fetch_text(url) -> str` (the caller sends it through the role: tags, port)."""
        added: List[str] = []
        while self.pending_source_maps:
            url = self.pending_source_maps.pop(0)
            if not self.config.is_host_in_scope(url):
                continue
            try:
                added += self.scan_source_map(url, await fetch_text(url))
            except Exception:
                self._scanned_urls.add(url)
        return added

    async def fetch_source_maps_http(self, headers: Dict[str, str] | None = None, proxy: str | None = None) -> List[str]:
        """fetch_source_maps over httpx, tagged and through the role's proxy like the OpenAPI probe."""
        if not self.pending_source_maps:
            return []
        kwargs: Dict[str, object] = {"timeout": 10.0, "verify": False, "follow_redirects": False,
                                     "headers": dict(headers or {})}
        if proxy:
            kwargs["proxy"] = proxy
        async with httpx.AsyncClient(**kwargs) as client:
            async def get(url: str) -> str:
                r = await client.get(url)
                return r.text if r.status_code == 200 and len(r.content) < 30_000_000 else ""

            return await self.fetch_source_maps(get)

    def _effective(self):
        """Findings without GET guesses that a real call site contradicts."""
        for key, item in self._findings.items():
            method, path_tpl = item[0], item[1]
            if method == "GET" and item[3] == TriggerType.GHOST_IN_JS:
                seen = self._call_methods.get(path_tpl)
                if seen and "GET" not in seen:
                    continue
            yield key, item

    def _collect_routes(self, text: str, short_src: str) -> None:
        base = self.config.target_url
        parsed = urlparse(base)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        for match in HASH_ROUTE_RE.finditer(text):
            frag = match.group(1)
            if ROUTE_SKIP_RE.search(frag) or len(frag) > 120:
                continue
            self.routes.setdefault(f"{origin}/{frag}", short_src)
        for match in ROUTER_PATH_RE.finditer(text):
            path = match.group(1)
            # Parametrised routes (/orders/:id) cannot be opened without a real id -> skip
            if ":" in path or "*" in path or ROUTE_SKIP_RE.search(path) or STATIC_NOISE_RE.search(path):
                continue
            uses_hash = "#/" in base or any("/#/" in r for r in self.routes)
            url = f"{origin}/#{path}" if uses_hash else f"{origin}{path}"
            self.routes.setdefault(url, short_src)

    def map_keys(self) -> Set[str]:
        """Every endpoint key the static map says should exist."""
        return {k for k, _ in self._effective()}

    def finding_source(self, key: str) -> str:
        item = self._findings.get(key)
        if not item:
            return ""
        return "openapi" if item[3] == TriggerType.OPENAPI_SEED else f"js:{item[2]}"

    def probe_candidates(self, existing_keys: Set[str]) -> List[Tuple[str, str]]:
        """(endpoint_key, absolute_url) of mapped GET endpoints safe to call directly."""
        from mythcrawl.network.safety import is_destructive_get_url

        out: List[Tuple[str, str]] = []
        existing_paths = {k.split(" ", 1)[1] for k in existing_keys if " " in k}
        for key, (method, path_tpl, _src, _trig, gql_op) in self._effective():
            if method != "GET" or gql_op or key in existing_keys or path_tpl in existing_paths:
                continue
            if "{" in path_tpl or is_destructive_get_url(path_tpl):
                continue
            url = self._absolute_urls.get(key) or urljoin(self.config.target_url.rstrip("/") + "/", path_tpl.lstrip("/"))
            if self.config.is_host_in_scope(url):
                out.append((key, url))
        return out

    async def probe_openapi_seeds(
        self,
        base_url: str,
        headers: Dict[str, str] | None = None,
        proxy: str | None = None,
    ) -> List[str]:
        """Probe well-known OpenAPI locations; tagged and sent through the role's proxy like browser traffic."""
        added: List[str] = []
        client_kwargs: Dict[str, object] = {
            "timeout": 3.0,
            "verify": False,
            "follow_redirects": False,
            "headers": dict(headers or {}),
        }
        if proxy:
            client_kwargs["proxy"] = proxy
        async with httpx.AsyncClient(**client_kwargs) as client:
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
                    base_path = str(data.get("basePath") or "").rstrip("/")  # Swagger 2
                    for raw_path, methods_obj in paths.items():
                        if not isinstance(methods_obj, dict):
                            continue
                        path_tpl = _normalize_static_path(base_path + str(raw_path))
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
        for key, (method, path_tpl, source_file, trig, gql_op) in self._effective():
            # Avoid duplicating an endpoint already seen under any real method if this was a heuristic GET guess
            if key in existing_keys:
                continue
            # a bare-literal GET guess is redundant once the path was seen live under any method;
            # a call-site finding (real method) is not
            if trig == TriggerType.GHOST_IN_JS and path_tpl in existing_paths and method not in self._call_methods.get(path_tpl, set()):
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
