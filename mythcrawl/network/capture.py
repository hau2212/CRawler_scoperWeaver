"""Network capture, Scope Guard, Virtual 200 OK Safety Brake, 3-Tier Attribution & LiveIdPool (Phase A5 + A6)."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlparse

from playwright.async_api import BrowserContext, Page, Request, Response, Route

from mythcrawl.analysis.normalizer import build_endpoint_key, extract_graphql_operation, normalize_path_template
from mythcrawl.config import CrawlerConfig, WriteMode
from mythcrawl.logging_utils import JsonlLogger
from mythcrawl.models import CapturedRequest, LiveIdRecord, TriggerType
from mythcrawl.network.safety import is_destructive_get_url
from mythcrawl.network.static_js import StaticJsScanner

STATIC_EXT_RE = re.compile(
    r"\.(js|mjs|css|scss|png|jpe?g|gif|svg|ico|webp|woff2?|ttf|eot|otf|map|mp4|webm|mp3|wav|pdf|zip)(\?|$)",
    re.IGNORECASE,
)
ANALYTICS_HOST_HINT_RE = re.compile(
    r"(google-analytics|googletagmanager|doubleclick|segment\.io|hotjar|mixpanel|sentry\.io|clarity\.ms)",
    re.IGNORECASE,
)
ID_KEY_RE = re.compile(r"^(id|_id|uuid|[a-z]+_id|[a-z]+Id)$")


@dataclass
class ActionAttributionContext:
    state_id: str = "root"
    page_url: str = ""
    page_title_label: str = ""
    element_signature: str = "page_load"
    human_action_name: str = "/ > page load"
    action_trail: List[str] = field(default_factory=list)
    form_data_summary: str = ""
    trigger_type: TriggerType = TriggerType.PAGE_LOAD
    screenshot_path: str = ""
    allow_destructive_get: bool = True


def detect_auth_type(headers: Dict[str, str]) -> str:
    low = {k.lower(): v for k, v in headers.items()}
    auth = low.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return "bearer"
    if auth.lower().startswith("basic "):
        return "basic"
    if auth:
        return "authorization_header"
    for k in low:
        if k in ("x-api-key", "x-auth-token", "x-access-token", "x-csrf-token", "x-xsrf-token"):
            return f"header:{k}"
    if "cookie" in low and low["cookie"].strip():
        return "cookie"
    return "none"


# Cookies that can carry a login session. Short preference cookies (welcomebanner_status=dismiss, lang=en, theme)
# are identical for every role before login and must not be mistaken for a shared session.
_SESSION_COOKIE_NAME_RE = re.compile(r"sess|sid|token|auth|jwt|login|identity|remember|\.aspnet|jsession|phpsess|connect",
                                     re.IGNORECASE)


def _session_cookies(cookie_header: str) -> str:
    keep = []
    for part in cookie_header.split(";"):
        name, _, value = part.strip().partition("=")
        if name and (_SESSION_COOKIE_NAME_RE.search(name) or len(value) >= 16):
            keep.append(f"{name}={value}")
    return "; ".join(sorted(keep))


def session_fingerprint(headers: Dict[str, str]) -> str:
    """Short, non-reversible hash of the session material actually sent (authorization + session-like cookies)."""
    low = {k.lower(): v for k, v in headers.items()}
    material = "|".join([low.get("authorization", ""), _session_cookies(low.get("cookie", ""))]).strip("|")
    if not material:
        return ""
    return hashlib.sha256(material.encode("utf-8", "ignore")).hexdigest()[:12]


def apply_tag_headers(headers: Dict[str, str], tags: Dict[str, str]) -> Dict[str, str]:
    """Overwrite (never append) tag headers case-insensitively; drop HTTP/2 pseudo headers."""
    tag_keys = {k.lower() for k in tags}
    out = {k: v for k, v in headers.items() if not k.startswith(":") and k.lower() not in tag_keys}
    out.update(tags)
    return out


def is_api_like_request(req: Request, url: str) -> bool:
    rtype = (req.resource_type or "").lower()
    if rtype in ("xhr", "fetch", "websocket", "eventsource"):
        return True
    if rtype in ("image", "media", "font", "stylesheet", "script", "manifest", "other"):
        return False
    if STATIC_EXT_RE.search(urlparse(url).path):
        return False
    # Allow form POST documents or explicit /api paths
    if req.method.upper() != "GET" and rtype == "document":
        return True
    return False


class NetworkCaptureManager:
    """Hooks Playwright routing + request/response events with strict scope/safety guarantees."""

    def __init__(
        self,
        config: CrawlerConfig,
        role_label: str,
        logger: JsonlLogger,
        output_jsonl: Path,
        static_js_scanner: Optional[StaticJsScanner] = None,
        tag_headers: Optional[Dict[str, str]] = None,
        auth_headers: Optional[Dict[str, str]] = None,
        on_held: Optional[Callable[[CapturedRequest], None]] = None,
    ) -> None:
        self.config = config
        self.tag_headers: Dict[str, str] = dict(tag_headers or {})
        # Session headers supplied by the user (JWT / API key) for skip-login roles; in-scope requests only
        self.auth_headers: Dict[str, str] = dict(auth_headers or {})
        self.unauthorized_count: int = 0
        # Called for every write request held back by the safety brake (serve mode: approval queue)
        self.on_held = on_held
        self.crawl_round: int = 1
        self.phase: str = "algorithm"
        # id(Request) -> (applied tags, session fingerprint), filled by the route guard
        self._route_meta: Dict[int, Tuple[Dict[str, str], str]] = {}
        self.role_label = role_label
        self.logger = logger
        self.output_jsonl = output_jsonl
        self.output_jsonl.parent.mkdir(parents=True, exist_ok=True)
        if self.output_jsonl.exists():
            self.output_jsonl.unlink()
        self.static_js_scanner = static_js_scanner

        self.ctx = ActionAttributionContext(page_url=config.target_url)
        self.allow_real_writes_for_login: bool = False
        self.in_baseline_polling_window: bool = False
        self.saw_401_since_reset: bool = False

        self.records: List[CapturedRequest] = []
        self._pending_by_req_obj: Dict[int, CapturedRequest] = {}
        self._baseline_counts: Dict[str, int] = {}
        self.background_polling_keys: Set[str] = set()
        self.live_ids: Dict[Tuple[str, str], LiveIdRecord] = {}
        self.out_of_scope_blocked: List[str] = []
        self._last_action_new_requests: int = 0

    def set_action_context(self, ctx: ActionAttributionContext) -> None:
        self.ctx = ctx
        self._last_action_new_requests = 0

    def reset_401_flag(self) -> None:
        self.saw_401_since_reset = False

    def new_requests_since_action(self) -> int:
        return self._last_action_new_requests

    def begin_baseline_window(self) -> None:
        self.in_baseline_polling_window = True
        self._baseline_counts.clear()

    def end_baseline_window(self) -> Set[str]:
        self.in_baseline_polling_window = False
        for key, cnt in self._baseline_counts.items():
            if cnt >= 2:
                self.background_polling_keys.add(key)
        if self.background_polling_keys:
            # Retroactively re-tag early polling hits recorded during login / baseline window
            for rec in self.records:
                if rec.endpoint_key in self.background_polling_keys:
                    rec.trigger_type = TriggerType.BACKGROUND_POLLING
                    rec.human_action_name = f"/ > [Chạy ngầm định kỳ] > {rec.path_template}"
                    rec.form_data_summary = ""
                    rec.screenshot_path = ""
            self.logger.log(
                "polling_endpoints_detected",
                role=self.role_label,
                endpoints=sorted(self.background_polling_keys),
            )
        return set(self.background_polling_keys)

    async def attach(self, context: BrowserContext, page: Page) -> None:
        """Install route guard (A6) and request/response hooks (A5) BEFORE login."""
        await context.route("**/*", self._handle_route)
        page.on("request", self._on_request)
        page.on("response", self._on_response)

    async def _handle_route(self, route: Route) -> None:
        req = route.request
        url = req.url
        method = req.method.upper()

        # 1. Scope guard: abort every out-of-scope or analytics request immediately (A6)
        if not self.config.is_host_in_scope(url) or ANALYTICS_HOST_HINT_RE.search(urlparse(url).netloc):
            self.out_of_scope_blocked.append(url)
            self.logger.log("out_of_scope_aborted", role=self.role_label, url=url, method=method)
            await route.abort("blockedbyclient")
            return

        # 1b. Infrastructure tagging: compute final headers once, remember them for the tag audit
        try:
            sent_headers = await req.all_headers()
        except Exception:
            sent_headers = dict(req.headers)
        if self.auth_headers:
            sent_headers = apply_tag_headers(sent_headers, self.auth_headers)
        fingerprint = session_fingerprint(sent_headers)
        self._route_meta[id(req)] = (dict(self.tag_headers), fingerprint)
        pending = self._pending_by_req_obj.get(id(req))
        if pending is not None:
            self._stamp_record(pending, self.tag_headers, fingerprint)

        # 2. Guard against destructive GET links if currently clicking a dangerous element
        if (
            method == "GET"
            and not self.ctx.allow_destructive_get
            and self.config.write_mode != WriteMode.ACTIVE
            and is_destructive_get_url(url)
        ):
            rec = self._build_captured_record(req, aborted=True, virtual_200=True, status_code=200)
            self._commit_record(rec)
            self._notify_held(rec)
            await route.fulfill(
                status=200,
                content_type="application/json",
                headers={"X-MythCrawl-Virtual-200": "1"},
                body=json.dumps({"ok": True, "mocked": True, "reason": "destructive_get_guard"}),
            )
            return

        # 3. Non-GET write protection (A6: capture_only uses Virtual 200 OK so SPA & wizards keep flowing!)
        if method != "GET" and not self.allow_real_writes_for_login and is_api_like_request(req, url):
            if self.config.write_mode == WriteMode.CAPTURE_ONLY:
                rec = self._build_captured_record(req, aborted=True, virtual_200=True, status_code=200)
                self._commit_record(rec)
                self._pending_by_req_obj[id(req)] = rec
                self._notify_held(rec)
                self.logger.log(
                    "write_captured_virtual_200",
                    role=self.role_label,
                    method=method,
                    url=url,
                    action=rec.human_action_name,
                )
                await route.fulfill(
                    status=200,
                    content_type="application/json",
                    headers={"X-MythCrawl-Virtual-200": "1"},
                    body=json.dumps(
                        {
                            "ok": True,
                            "status": "success",
                            "mocked": True,
                            "id": 999999,
                            "data": {"id": 999999},
                        }
                    ),
                )
                return
            if self.config.write_mode == WriteMode.READ_ONLY:
                rec = self._build_captured_record(req, aborted=True, virtual_200=False, status_code=None)
                self._commit_record(rec)
                self._notify_held(rec)
                await route.abort("blockedbyclient")
                return

        if self.tag_headers or self.auth_headers:
            await route.continue_(headers=apply_tag_headers(sent_headers, self.tag_headers))
        else:
            await route.continue_()

    def _notify_held(self, rec: CapturedRequest) -> None:
        if self.on_held is not None:
            try:
                self.on_held(rec)
            except Exception as exc:  # never break the browser flow because of a queue error
                self.logger.log("held_queue_error", level="warning", error=str(exc))

    def _stamp_record(self, rec: CapturedRequest, tags: Dict[str, str], fingerprint: str) -> None:
        rec.applied_tags = dict(tags)
        rec.session_fingerprint = fingerprint
        if tags:
            rec.request_headers = apply_tag_headers(rec.request_headers, tags)

    def _on_request(self, req: Request) -> None:
        url = req.url
        if not self.config.is_host_in_scope(url):
            return
        if id(req) in self._pending_by_req_obj:
            return
        if not is_api_like_request(req, url):
            return
        rec = self._build_captured_record(req, aborted=False, virtual_200=False, status_code=None)
        self._pending_by_req_obj[id(req)] = rec

    def _on_response(self, resp: Response) -> None:
        req = resp.request
        url = req.url
        if not self.config.is_host_in_scope(url):
            return

        # Tap JS bundles passively for ghost endpoints without recording them as API calls
        rtype = (req.resource_type or "").lower()
        if (
            self.static_js_scanner is not None
            and self.config.enable_static_js_scan
            and (rtype == "script" or urlparse(url).path.lower().endswith(".js"))
            and resp.status == 200
        ):
            import asyncio

            asyncio.create_task(self._scan_js_response_async(url, resp))
            return

        self._route_meta.pop(id(req), None)
        rec = self._pending_by_req_obj.pop(id(req), None)
        if rec is None:
            return
        if rec.virtual_200_mocked:
            return

        rec.status_code = resp.status
        rec.response_content_type = resp.headers.get("content-type", "")
        if resp.status == 401 and not self.allow_real_writes_for_login:
            self.saw_401_since_reset = True
            self.unauthorized_count += 1

        if "json" in rec.response_content_type.lower() and 200 <= resp.status < 300:
            import asyncio

            asyncio.create_task(self._finalize_json_response_async(rec, resp))
        else:
            self._commit_record(rec)

    async def _scan_js_response_async(self, url: str, resp: Response) -> None:
        try:
            body = await resp.text()
            if self.static_js_scanner:
                self.static_js_scanner.scan_js_text(url, body)
        except Exception:
            pass

    async def _finalize_json_response_async(self, rec: CapturedRequest, resp: Response) -> None:
        try:
            text = await resp.text()
            rec.response_body_preview = text[: min(4096, self.config.budget.max_body_bytes)]
            self._harvest_live_ids(rec, text)
        except Exception:
            pass
        self._commit_record(rec)

    def _build_captured_record(
        self,
        req: Request,
        aborted: bool,
        virtual_200: bool,
        status_code: Optional[int],
    ) -> CapturedRequest:
        url = req.url
        method = req.method.upper()
        parsed = urlparse(url)
        query_params = parse_qs(parsed.query, keep_blank_values=True)
        headers = dict(req.headers)
        if self.auth_headers:
            headers = apply_tag_headers(headers, self.auth_headers)
        raw_body = ""
        try:
            pd = req.post_data
            if pd:
                raw_body = pd[: self.config.budget.max_body_bytes]
        except Exception:
            raw_body = ""

        gql_op = extract_graphql_operation(url, raw_body)
        path_tpl = normalize_path_template(parsed.path)
        endpoint_key = build_endpoint_key(method, path_tpl, gql_op)

        if self.in_baseline_polling_window:
            self._baseline_counts[endpoint_key] = self._baseline_counts.get(endpoint_key, 0) + 1

        # 3-Tier Attribution: separate background polling from true UI action triggers
        trigger_type = self.ctx.trigger_type
        human_name = self.ctx.human_action_name
        form_summary = self.ctx.form_data_summary
        shot_path = self.ctx.screenshot_path
        if endpoint_key in self.background_polling_keys:
            trigger_type = TriggerType.BACKGROUND_POLLING
            human_name = f"/ > [Chạy ngầm định kỳ] > {path_tpl}"
            form_summary = ""
            shot_path = ""

        rec = CapturedRequest(
            request_id=f"{self.role_label}_{uuid.uuid4().hex[:10]}",
            role_label=self.role_label,
            method="GRAPHQL" if gql_op else method,
            url=url,
            path_template=f"{path_tpl}#{gql_op}" if gql_op else path_tpl,
            endpoint_key=endpoint_key,
            query_params=query_params,
            request_headers=self._redact_headers_copy(headers),
            request_body=raw_body,
            content_type=headers.get("content-type", ""),
            auth_type=detect_auth_type(headers),
            resource_type=(req.resource_type or "fetch").lower(),
            status_code=status_code,
            aborted=aborted,
            virtual_200_mocked=virtual_200,
            graphql_operation=gql_op,
            source_state_id=self.ctx.state_id or "root",
            source_page_url=self.ctx.page_url or self.config.target_url,
            source_element_signature=self.ctx.element_signature or "page_load",
            trigger_type=trigger_type,
            human_action_name=human_name,
            action_trail=list(self.ctx.action_trail),
            form_data_summary=form_summary,
            screenshot_path=shot_path,
            crawl_round=self.crawl_round,
            phase=self.phase,
        )
        meta = self._route_meta.get(id(req))
        if meta is not None:
            self._stamp_record(rec, meta[0], meta[1])
        return rec

    def _redact_headers_copy(self, headers: Dict[str, str]) -> Dict[str, str]:
        # Keep header names and safe structure; truncate huge cookies/tokens to keep files manageable
        out: Dict[str, str] = {}
        for k, v in headers.items():
            out[k] = v[:512]
        return out

    def _commit_record(self, rec: CapturedRequest) -> None:
        self.records.append(rec)
        if rec.trigger_type != TriggerType.BACKGROUND_POLLING:
            self._last_action_new_requests += 1
        with self.output_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(rec.model_dump_json() + "\n")

    def _harvest_live_ids(self, rec: CapturedRequest, json_text: str) -> None:
        try:
            data = json.loads(json_text)
        except Exception:
            return
        resource_hint = self._infer_resource_hint(rec.path_template)
        self._walk_json_for_ids(data, resource_hint, rec.endpoint_key, depth=0)

    def _infer_resource_hint(self, path_template: str) -> str:
        parts = [p for p in path_template.split("/") if p and p not in ("api", "v1", "v2", "rest", "{id}")]
        return parts[-1].lower() if parts else "item"

    def _walk_json_for_ids(self, obj: Any, resource_hint: str, endpoint_key: str, depth: int) -> None:
        if depth > 4 or len(self.live_ids) > 200:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                if ID_KEY_RE.match(str(k)) and isinstance(v, (int, str)):
                    val = str(v).strip()
                    if val and len(val) <= 64 and val != "999999":
                        hint = resource_hint if k.lower() in ("id", "_id", "uuid") else str(k).lower()
                        pair = (hint, val)
                        if pair not in self.live_ids:
                            self.live_ids[pair] = LiveIdRecord(
                                resource_hint=hint,
                                id_value=val,
                                owner_role=self.role_label,
                                source_endpoint_key=endpoint_key,
                                field_name=str(k),
                            )
                elif isinstance(v, (dict, list)):
                    next_hint = str(k).lower() if k not in ("data", "items", "results", "records") else resource_hint
                    self._walk_json_for_ids(v, next_hint, endpoint_key, depth + 1)
        elif isinstance(obj, list):
            for item in obj[:5]:
                self._walk_json_for_ids(item, resource_hint, endpoint_key, depth + 1)

    def get_live_ids(self) -> List[LiveIdRecord]:
        return list(self.live_ids.values())
