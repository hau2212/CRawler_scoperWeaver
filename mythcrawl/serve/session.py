"""CrawlSession: long-lived state behind the MCP tools (one target, N roles, each with its own browser + egress port).

The agent (ScopeWeaver) decides; this class executes. Hard guarantees that do NOT depend on the agent:
- every request leaves through the role's egress port (tags + session stamped by mitmproxy) and is also stamped
  by the in-browser route guard / explicit headers — the agent never supplies tags or tokens;
- out-of-scope URLs are refused before anything is sent;
- write requests (POST/PUT/PATCH/DELETE) are HELD in a queue; they are only sent by `send_held`, which is the
  tool call ScopeWeaver's interception rule turns into a human approval.
"""

from __future__ import annotations

import asyncio
import itertools
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from mythcrawl.analysis.normalizer import build_endpoint_key, extract_graphql_operation, normalize_path_template
from mythcrawl.analysis.reconciler import reconcile_multi_role_runs, save_reconciliation_artifacts
from mythcrawl.analysis.tag_audit import audit_tags
from mythcrawl.browser.driver import BrowserDriver
from mythcrawl.config import CrawlerConfig, RoleConfig, WriteMode
from mythcrawl.engine.finalize import finalize_role_run
from mythcrawl.engine.state_manager import StateManager, build_human_action_name
from mythcrawl.engine.traversal import TraversalEngine, generate_deterministic_field_value
from mythcrawl.logging_utils import JsonlLogger
from mythcrawl.models import CapturedRequest, ElementInfo, RoleRun, TriggerType, utc_now_iso
from mythcrawl.network.capture import ActionAttributionContext, NetworkCaptureManager
from mythcrawl.network.safety import classify_element_heuristic
from mythcrawl.network.static_js import StaticJsScanner
from mythcrawl.output.excel_builder import build_excel_report
from mythcrawl.serve.egress import EgressMap, RoleEgress
from mythcrawl.serve import verify as vfy
from mythcrawl.weaver.bridge import WeaverBridge

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
DROP_REPLAY_HEADERS = {"cookie", "host", "content-length", "connection", "accept-encoding", "transfer-encoding"}


class SessionError(Exception):
    """A problem the agent can act on (message is returned to it verbatim)."""


class HeldRequest(BaseModel):
    id: str
    role: str
    method: str
    url: str
    headers: Dict[str, str] = Field(default_factory=dict)
    body: str = ""
    source: str = "browser"  # browser (safety brake) | agent (http_request)
    ui_action: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    status: str = "pending"  # pending | sent | rejected
    reason: str = ""
    result_status: Optional[int] = None


@dataclass
class RoleHandle:
    role: RoleConfig
    port: int
    context: Any = None
    page: Any = None
    capture: Optional[NetworkCaptureManager] = None
    scanner: Optional[StaticJsScanner] = None
    state_mgr: Optional[StateManager] = None
    engine: Optional[TraversalEngine] = None
    run: Optional[RoleRun] = None
    elements: List[ElementInfo] = field(default_factory=list)
    auth_ok: bool = False
    auth_message: str = ""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class CrawlSession:
    def __init__(
        self,
        base_config: Optional[CrawlerConfig],
        workdir: Path,
        egress: Any = None,  # EgressRunner or None (tests / no mitmproxy)
        port_base: int = 8081,
    ) -> None:
        self.base_config = base_config
        self.workdir = workdir
        self.egress = egress
        self.port_base = port_base
        self.config: Optional[CrawlerConfig] = None
        self.driver: Optional[BrowserDriver] = None
        self.logger: Optional[JsonlLogger] = None
        self.roles: Dict[str, RoleHandle] = {}
        self.held: Dict[str, HeldRequest] = {}
        self._held_seq = itertools.count(1)
        self.lock = asyncio.Lock()
        self.started_at = ""
        self.sessions_dir = workdir / "sessions"
        self._soft404_cache: Dict[str, Any] = {}

    def forget_saved_sessions(self) -> None:
        """Drop saved browser sessions (credentials may have changed)."""
        for f in self.sessions_dir.glob("*_state.json"):
            f.unlink(missing_ok=True)

    # ------------------------------------------------------------------ helpers

    def _require(self, role: str) -> RoleHandle:
        if not self.roles:
            raise SessionError("No active session. Call start_session first.")
        h = self.roles.get(role)
        if h is None:
            raise SessionError(f"Unknown role '{role}'. Roles: {', '.join(self.roles)}")
        if not h.auth_ok:
            raise SessionError(f"Role '{role}' is not authenticated: {h.auth_message}")
        return h

    def _check_scope(self, url: str) -> None:
        assert self.config is not None
        if not self.config.is_host_in_scope(url):
            raise SessionError(f"Refused: {url} is out of scope ({', '.join(self.config.scope_hosts)}).")

    def _tags(self, h: RoleHandle) -> Dict[str, str]:
        assert self.config is not None
        return self.config.tag_headers_for_role(h.role)

    def _on_held(self, role: str, rec: CapturedRequest) -> None:
        hid = f"H{next(self._held_seq)}"
        self.held[hid] = HeldRequest(
            id=hid, role=role, method=rec.method if rec.method != "GRAPHQL" else "POST", url=rec.url,
            headers=dict(rec.request_headers), body=rec.request_body, source="browser",
            ui_action=rec.human_action_name,
        )

    def _new_records(self, h: RoleHandle, since: int) -> List[Dict[str, Any]]:
        assert h.capture is not None
        out = []
        for r in h.capture.records[since:]:
            if r.trigger_type == TriggerType.BACKGROUND_POLLING:
                continue
            out.append({"method": r.method, "path": r.path_template, "status": r.status_code,
                        "held": bool(r.virtual_200_mocked or r.aborted)})
        return out[:40]

    def _new_held(self, since_ids: set) -> List[Dict[str, Any]]:
        return [{"held_id": k, "method": v.method, "url": v.url} for k, v in self.held.items() if k not in since_ids]

    async def _refresh_egress_cookies(self, h: RoleHandle) -> None:
        """Expose the role's live session to non-browser clients of its port (curl / Burp Repeater via port)."""
        if self.egress is None or h.context is None or self.config is None:
            return
        try:
            cookies = await h.context.cookies(self.config.target_url)
        except Exception:
            return
        self._egress_map.ports[h.port].cookie = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
        self.egress.write_map(self._egress_map)

    def _record_agent_request(self, h: RoleHandle, method: str, url: str, headers: Dict[str, str], body: str,
                              status: Optional[int], content_type: str, preview: str, label: str,
                              trigger: TriggerType = TriggerType.AGENT_REQUEST, phase: str = "weaver") -> CapturedRequest:
        assert h.capture is not None
        parsed = urlparse(url)
        gql = extract_graphql_operation(url, body or "")
        path_tpl = normalize_path_template(parsed.path)
        from urllib.parse import parse_qs

        rec = CapturedRequest(
            request_id=f"{h.role.label}_{uuid.uuid4().hex[:10]}", role_label=h.role.label,
            method="GRAPHQL" if gql else method, url=url,
            path_template=f"{path_tpl}#{gql}" if gql else path_tpl,
            endpoint_key=build_endpoint_key(method, path_tpl, gql),
            query_params=parse_qs(parsed.query, keep_blank_values=True),
            request_headers={k: str(v)[:512] for k, v in headers.items()}, request_body=(body or "")[:16384],
            content_type=headers.get("Content-Type", headers.get("content-type", "")),
            auth_type="session", resource_type="fetch", status_code=status, response_content_type=content_type,
            response_body_preview=preview[:4096], source_page_url=h.page.url if h.page else "",
            source_element_signature="agent_request", trigger_type=trigger,
            human_action_name=label, applied_tags=self._tags(h), crawl_round=0, phase=phase,
        )
        h.capture._commit_record(rec)
        return rec

    async def _fetch(self, h: RoleHandle, method: str, url: str, headers: Dict[str, str], body: str) -> Dict[str, Any]:
        """Send through the role's browser context (its cookies, its egress port) with tags/session pinned."""
        final_headers = {k: v for k, v in headers.items() if k.lower() not in DROP_REPLAY_HEADERS}
        for key, value in {**h.role.extra_headers, **self._tags(h)}.items():
            for existing in [k for k in final_headers if k.lower() == key.lower()]:
                del final_headers[existing]
            final_headers[key] = value
        resp = await h.context.request.fetch(url, method=method, headers=final_headers,
                                             data=body if body else None, timeout=20000, max_redirects=0)
        try:
            text = await resp.text()
        except Exception:
            text = ""
        ctype = resp.headers.get("content-type", "")
        return {"status": resp.status, "content_type": ctype, "body_preview": text[:4000],
                "_text": text, "_len": len(text),
                "response_headers": {k: v for k, v in resp.headers.items()
                                     if k.lower() in ("content-type", "location", "set-cookie", "www-authenticate")},
                "_headers": final_headers}

    # ------------------------------------------------------------------ lifecycle

    async def start(self, target_url: Optional[str] = None, roles: Optional[List[str]] = None,
                    extra_scope_hosts: Optional[List[str]] = None, restart: bool = False,
                    fresh_login: bool = False) -> Dict[str, Any]:
        async with self.lock:
            # Several agents/workers may call start_session: reuse a compatible running session instead of
            # tearing down browsers another worker is using.
            if self.roles and self.config is not None and not restart:
                same_target = not target_url or target_url.rstrip("/") == self.config.target_url.rstrip("/")
                same_roles = not roles or set(roles) <= set(self.roles)
                if same_target and same_roles:
                    return {"already_active": True, "note": "session reused; pass restart=true to start over",
                            **self.status()}
            await self._stop_unlocked()
            if self.base_config is None:
                raise SessionError("No crawl configuration yet — open the MythCrawl console (http://localhost:8765/ui) "
                                   "and save target + roles first.")
            data = self.base_config.model_dump()
            configured = str(data.get("target_url") or "").rstrip("/")
            if target_url and target_url.rstrip("/") != configured:
                # a different application: the console's scope list belongs to the configured target, not this one
                data["target_url"] = target_url
                data["scope_hosts"] = list(extra_scope_hosts or [])
            elif extra_scope_hosts:
                data["scope_hosts"] = list(data.get("scope_hosts") or []) + list(extra_scope_hosts)
            cfg = CrawlerConfig.model_validate(data)
            selected = [r for r in cfg.ordered_roles() if not roles or r.label in roles]
            if not selected:
                raise SessionError(f"No matching roles. Configured: {', '.join(r.label for r in cfg.roles)}")
            run_dir = self.workdir / time.strftime("run-%Y%m%d-%H%M%S")
            run_dir.mkdir(parents=True, exist_ok=True)
            cfg.output_dir = str(run_dir)
            cfg.weaver.enabled = False  # the brain is the calling agent, not the built-in Weaver phase
            self.config = cfg
            self.logger = JsonlLogger(run_dir / "telemetry.jsonl")

            # 1. Egress: one port per role
            self._soft404_cache = {}
            self._egress_map = EgressMap(scope_hosts=list(cfg.scope_hosts))
            for idx, role in enumerate(selected):
                port = self.port_base + idx
                if not role.manual_login:
                    # saved sessions live with this server's data, one file per role
                    safe = re.sub(r"[^a-z0-9_-]", "_", role.label.lower())
                    role.storage_state_path = str(self.sessions_dir / f"{safe}_state.json")
                self.roles[role.label] = RoleHandle(role=role, port=port)
                self._egress_map.ports[port] = RoleEgress(
                    role=role.label, tags=cfg.tag_headers_for_role(role), headers=dict(role.extra_headers),
                    cookie="; ".join(f"{c['name']}={c['value']}" for c in role.cookies),
                )
                if self.egress is not None:
                    role.proxy = self.egress.proxy_url(port)
            if self.egress is not None:
                await asyncio.to_thread(self.egress.start, self._egress_map)

            # 2. Browsers + login
            self.driver = BrowserDriver(cfg, self.logger)
            await self.driver.start()
            result = []
            for label, h in self.roles.items():
                h.scanner = StaticJsScanner(cfg) if cfg.enable_static_js_scan else None
                h.capture = NetworkCaptureManager(
                    config=cfg, role_label=label, logger=self.logger,
                    output_jsonl=run_dir / f"api_capture_{label}.jsonl", static_js_scanner=h.scanner,
                    tag_headers=cfg.tag_headers_for_role(h.role), auth_headers=h.role.extra_headers,
                    on_held=lambda rec, _l=label: self._on_held(_l, rec),
                )
                h.context, h.page = await self.driver.create_role_context(h.role, load_existing_state=not fresh_login)
                if fresh_login and h.role.storage_state_path and not h.role.manual_login:
                    Path(h.role.storage_state_path).unlink(missing_ok=True)  # really test the credentials
                await h.capture.attach(h.context, h.page)
                h.state_mgr = StateManager(self.driver, h.role, cfg.target_url)
                try:
                    h.auth_ok, h.auth_message = await self._authenticate(h)
                except Exception as exc:  # one broken role must not abort the whole session
                    h.auth_ok, h.auth_message = False, f"{type(exc).__name__}: {str(exc).splitlines()[0][:240]}"
                await self._refresh_egress_cookies(h)
                shot = self.driver.last_login_screenshot.get(label, "")
                result.append({"role": label, "authenticated": h.auth_ok, "message": h.auth_message,
                               "screenshot": f"{run_dir.name}/{Path(shot).name}" if shot and not h.auth_ok else "",
                               "egress_port": h.port, "tags": cfg.tag_headers_for_role(h.role),
                               "auth_method": h.role.auth_method()})
            self.started_at = utc_now_iso()
            return {"target": cfg.target_url, "scope_hosts": cfg.scope_hosts, "write_mode": cfg.write_mode.value,
                    "roles": result, "output_dir": str(run_dir)}

    async def _authenticate(self, h: RoleHandle) -> tuple[bool, str]:
        assert self.driver is not None and h.capture is not None and self.config is not None
        role = h.role
        if role.manual_login and not Path(role.storage_state_path or "").exists():
            return False, f"no saved session — run `mythcrawl login --role {role.label}` on the host first"
        # Preflight: can this role's browser reach the target through its egress port (→ Burp → target)?
        reach = await self._reachability(h)
        if reach:
            return False, reach
        h.capture.allow_real_writes_for_login = True
        h.capture.set_action_context(ActionAttributionContext(
            state_id="auth_login", page_url=self.config.target_url, element_signature="login_flow",
            human_action_name="/ > Đăng nhập > submit", trigger_type=TriggerType.SUBMIT))
        try:
            ok = await self.driver.ensure_authenticated(h.context, h.page, role)
        finally:
            h.capture.allow_real_writes_for_login = False
        if not ok:
            detail = self.driver.last_login_error.get(role.label, f"login failed at {h.page.url}")
            login_reqs = [f"{r.method} {r.path_template} → {r.status_code if r.status_code is not None else '…'}"
                          for r in h.capture.records if r.source_element_signature == "login_flow"
                          and r.method not in ("GET",) and r.trigger_type != TriggerType.BACKGROUND_POLLING][-4:]
            if login_reqs:
                detail += "; request đăng nhập: " + ", ".join(login_reqs)
            else:
                detail += "; KHÔNG có request đăng nhập nào được gửi (nút chưa kích hoạt submit / bị chặn bởi JS)"
            return False, detail
        if role.session_check_url:
            res = await self._fetch(h, "GET", self._abs(role.session_check_url), {}, "")
            if not 200 <= res["status"] < 300:
                return False, f"session check {role.session_check_url} returned HTTP {res['status']}"
            return True, f"session check {role.session_check_url} → HTTP {res['status']}"
        return True, {"login": "logged in by script", "session": "session headers/cookies loaded",
                      "manual": "saved manual session loaded", "none": "no login needed"}[role.auth_method()]

    async def _reachability(self, h: RoleHandle) -> str:
        """'' when the target answers through the role's path; otherwise a precise network diagnosis."""
        assert self.config is not None
        via = f"egress port {h.port} → {self.egress.upstream or 'direct'}" if self.egress is not None else "direct"
        try:
            resp = await h.context.request.fetch(self.config.target_url, method="GET", timeout=15000, max_redirects=5)
        except Exception as exc:
            return (f"cannot reach {self.config.target_url} via {via}: {type(exc).__name__}: "
                    f"{str(exc).splitlines()[0][:200]}")
        if resp.status == 403 and resp.headers.get("x-mythcrawl-blocked"):
            return f"blocked by the role port ({resp.headers.get('x-mythcrawl-blocked')}) — check scope_hosts"
        if resp.status in (502, 503, 504):
            body = ""
            try:
                body = (await resp.text())[:160].replace("\n", " ")
            except Exception:
                pass
            return (f"HTTP {resp.status} from the proxy chain ({via}) — Burp/upstream could not reach "
                    f"{self.config.target_url}. {body}")
        return ""

    def _abs(self, url: str) -> str:
        from urllib.parse import urljoin

        assert self.config is not None
        return urljoin(self.config.target_url.rstrip("/") + "/", url)

    async def stop(self) -> Dict[str, Any]:
        async with self.lock:
            await self._stop_unlocked()
        return {"stopped": True}

    async def _stop_unlocked(self) -> None:
        for h in self.roles.values():
            try:
                if h.context is not None:
                    await h.context.close()
            except Exception:
                pass
        self.roles = {}
        if self.driver is not None:
            await self.driver.close()
            self.driver = None
        if self.egress is not None:
            await asyncio.to_thread(self.egress.stop)

    def status(self) -> Dict[str, Any]:
        if not self.roles or self.config is None:
            return {"active": False}
        return {
            "active": True, "target": self.config.target_url, "scope_hosts": list(self.config.scope_hosts),
            "started_at": self.started_at,
            "roles": [{"role": k, "authenticated": h.auth_ok, "egress_port": h.port,
                       "requests": len(h.capture.records) if h.capture else 0,
                       "swept": h.run is not None} for k, h in self.roles.items()],
            "held_pending": sum(1 for x in self.held.values() if x.status == "pending"),
        }

    # ------------------------------------------------------------------ deterministic sweep

    async def crawl_sweep(self, role: str, max_minutes: Optional[float] = None) -> Dict[str, Any]:
        h = self._require(role)
        assert self.config is not None and self.driver is not None and self.logger is not None
        async with h.lock:
            cfg = self.config
            if max_minutes:
                cfg = cfg.model_copy(update={"budget": cfg.budget.model_copy(
                    update={"max_time_seconds": max(10, int(max_minutes * 60))})})
            weaver = WeaverBridge(cfg.weaver, logger=self.logger, force_no_llm=True)
            h.engine = TraversalEngine(config=cfg, role=h.role, driver=self.driver, capture=h.capture,
                                       logger=self.logger, weaver=weaver, output_dir=Path(cfg.output_dir),
                                       static_js_scanner=h.scanner)
            run_rec = await h.engine.run(h.context, h.page)
            h.run = finalize_role_run(cfg, h.role, h.capture, h.scanner, run_rec, h.engine)
            await self._refresh_egress_cookies(h)
            cov = h.run.coverage
            live = [e for e in h.run.endpoints if not e.is_ghost_static]
            return {
                "role": role, "stop_reason": h.run.stop_reason, "states_visited": h.run.states_visited,
                "actions": h.run.actions_executed, "live_endpoints": len(live),
                "map_coverage": f"{cov.map_endpoints_reached}/{cov.map_endpoints} ({cov.map_coverage_pct}%)" if cov else "",
                "gaps": len(cov.uncovered) + len(cov.weaver_flagged) if cov else 0,
                "held_pending": sum(1 for x in self.held.values() if x.role == role and x.status == "pending"),
                "next": "call get_gaps(role) to see what the sweep could not handle",
            }

    # ------------------------------------------------------------------ one-call pipeline (T-25)

    async def auto_crawl(self, roles: Optional[List[str]] = None, max_minutes: Optional[float] = None,
                         sweep: bool = True, verify: bool = True) -> Dict[str, Any]:
        """Everything deterministic, every role in parallel: static map → UI sweep → bulk GET verification.
        The agent then only works on what is left (get_gaps)."""
        if not self.roles or self.config is None:
            raise SessionError("No active session. Call start_session first.")
        labels = [r for r in (roles or list(self.roles)) if r in self.roles]
        unknown = [r for r in (roles or []) if r not in self.roles]
        if unknown:
            raise SessionError(f"Unknown role(s) {', '.join(unknown)}. Roles: {', '.join(self.roles)}")
        skipped = [r for r in labels if not self.roles[r].auth_ok]
        labels = [r for r in labels if self.roles[r].auth_ok]
        t0 = time.monotonic()
        timings: Dict[str, float] = {}

        await asyncio.gather(*(self._static_phase(self.roles[r]) for r in labels))
        timings["static_map_s"] = round(time.monotonic() - t0, 1)

        sweeps: Dict[str, Any] = {}
        if sweep:
            t = time.monotonic()
            results = await asyncio.gather(*(self.crawl_sweep(r, max_minutes) for r in labels), return_exceptions=True)
            for r, res in zip(labels, results):
                sweeps[r] = ({"error": f"{type(res).__name__}: {str(res)[:200]}"} if isinstance(res, BaseException)
                             else {k: res[k] for k in ("stop_reason", "states_visited", "actions", "live_endpoints")})
            timings["sweep_s"] = round(time.monotonic() - t, 1)

        verified: Dict[str, Dict[str, Any]] = {r: {"reached": [], "denied": [], "error": [], "absent": 0,
                                                    "unfillable": []} for r in labels}
        if verify:
            t = time.monotonic()
            for _pass in range(2):  # pass 2 fills {id} with ids harvested by pass 1
                outs = await asyncio.gather(*(self._verify_role(r) for r in labels))
                for r, (outcomes, unfillable) in zip(labels, outs):
                    v = verified[r]
                    for o in outcomes:
                        if o.verdict == "absent":
                            v["absent"] += 1
                        elif o.verdict in v:
                            v[o.verdict].append(f"GET {o.template} → {o.status} ({o.source})")
                    v["unfillable"] = unfillable
            timings["verify_s"] = round(time.monotonic() - t, 1)
        timings["total_s"] = round(time.monotonic() - t0, 1)

        per_role = []
        for r in labels:
            h = self.roles[r]
            live = {rec.endpoint_key for rec in h.capture.records
                    if rec.trigger_type != TriggerType.BACKGROUND_POLLING} if h.capture else set()
            v = verified[r]
            per_role.append({
                "role": r, "endpoints_seen": len(live), "sweep": sweeps.get(r, {}),
                "verify": {"reached": len(v["reached"]), "denied": len(v["denied"]), "error": len(v["error"]),
                           "absent": v["absent"]},
                "reached_examples": v["reached"][:12], "denied_examples": v["denied"][:8],
                "needs_real_id": v["unfillable"][:15],
            })
        map_size = len(set().union(*(self.roles[r].scanner.map_keys() for r in labels if self.roles[r].scanner))) \
            if labels else 0
        return {
            "timings": timings, "static_map_endpoints": map_size, "roles": per_role,
            "skipped_not_authenticated": skipped,
            "held_pending": sum(1 for x in self.held.values() if x.status == "pending"),
            "next": "get_gaps(role) for each role: forms the sweep could not pass, write requests held, endpoints "
                    "that need a real id (needs_real_id). Work only on those.",
        }

    async def _static_phase(self, h: RoleHandle) -> None:
        assert self.config is not None
        if not h.scanner:
            return
        headers = {**h.role.extra_headers, **self._tags(h)}
        try:
            await h.scanner.probe_openapi_seeds(self.config.target_url, headers=headers, proxy=h.role.proxy)
            await h.scanner.fetch_source_maps_http(headers=headers, proxy=h.role.proxy)
        except Exception as exc:  # the map is a bonus: never fail the run on it
            if self.logger:
                self.logger.log("static_phase_error", role=h.role.label, error=str(exc)[:200], level="warning")

    def _seen_get_templates(self, h: RoleHandle) -> set:
        if not h.capture:
            return set()
        return {r.path_template for r in h.capture.records
                if r.method == "GET" and r.status_code is not None and r.trigger_type != TriggerType.BACKGROUND_POLLING}

    async def _soft404(self, h: RoleHandle, prefix: str) -> Optional[vfy.NotFoundSignature]:
        if prefix in self._soft404_cache:
            return self._soft404_cache[prefix]
        probe = prefix.rstrip("/") + "/" + vfy.PROBE_SEGMENT
        sig = None
        try:
            res = await self._fetch(h, "GET", self._abs(probe), {}, "")
            if res["status"] not in vfy.ABSENT_STATUSES:
                sig = vfy.signature_from(res["status"], res["content_type"], res["body_preview"], res["_len"], probe)
        except Exception:
            pass
        self._soft404_cache[prefix] = sig
        return sig

    async def _verify_role(self, label: str) -> tuple:
        h = self.roles[label]
        assert self.config is not None
        others = [x for k, x in self.roles.items() if k != label and x.capture]
        map_gets, all_known = set(), set()
        for x in self.roles.values():
            if x.scanner:
                for key in x.scanner.map_keys():
                    method, _, path = key.partition(" ")
                    if method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                        all_known.add(path)
                        if method == "GET":
                            map_gets.add(path)
            if x.capture:
                all_known |= {r.path_template for r in x.capture.records
                              if r.method != "GRAPHQL" and r.trigger_type != TriggerType.BACKGROUND_POLLING}
        other_gets = set().union(*(self._seen_get_templates(x) for x in others)) if others else set()
        own_ids = h.capture.get_live_ids() if h.capture else []
        other_ids = [i for x in others for i in x.capture.get_live_ids()]
        plan = vfy.plan_for_role(map_gets, other_gets, self._seen_get_templates(h), all_known, own_ids, other_ids)
        sem = asyncio.Semaphore(8)
        outcomes: List[vfy.Outcome] = []

        async def one(c: vfy.Candidate) -> None:
            url = self._abs(c.path)
            if not self.config.is_host_in_scope(url):
                return
            async with sem:
                try:
                    sig = await self._soft404(h, vfy.probe_prefix(c.template))
                    res = await self._fetch(h, "GET", url, {}, "")
                except Exception:
                    outcomes.append(vfy.Outcome(c.template, c.path, c.source, None, "error"))
                    return
            soft = bool(sig and sig.matches(res["status"], res["content_type"], res["body_preview"], res["_len"], c.path))
            verdict = vfy.classify_candidate(c, res["status"], res["content_type"], soft)
            outcomes.append(vfy.Outcome(c.template, c.path, c.source, res["status"], verdict, res["content_type"]))
            if verdict == "absent":
                return
            rec = self._record_agent_request(h, "GET", url, res["_headers"], "", res["status"], res["content_type"],
                                             res["body_preview"], f"[auto] kiểm chứng ({c.source}) GET {c.template}",
                                             trigger=TriggerType.GHOST_PROBE, phase="algorithm")
            if "json" in res["content_type"] and h.capture:
                h.capture._harvest_live_ids(rec, res["_text"])

        async with h.lock:
            await asyncio.gather(*(one(c) for c in plan.candidates))
        return outcomes, plan.unfillable

    def gaps(self, role: str) -> Dict[str, Any]:
        h = self._require(role)
        assert self.config is not None
        run = finalize_role_run(self.config, h.role, h.capture, h.scanner, h.run.model_copy() if h.run else None,
                                h.engine)
        cov = run.coverage
        flagged = []
        if h.engine:
            for (_sid, _sig), (st, label, reason) in h.engine.ai_targets.items():
                flagged.append({"page_url": st.url, "element": label, "reason": reason,
                                "how": "navigate(page_url) → page_snapshot → fill_form/click with sensible values"})
        return {
            "role": role,
            "flagged_by_algorithm": flagged,
            "map_only_endpoints": [{"endpoint": u.endpoint_key, "source": u.source, "reason": u.reason}
                                   for u in (cov.uncovered if cov else []) if not u.endpoint_key.startswith("ROUTE ")][:80],
            "unopened_routes": [u.endpoint_key[6:] for u in (cov.uncovered if cov else [])
                                if u.endpoint_key.startswith("ROUTE ")][:40],
            "held_pending": [x.model_dump(include={"id", "method", "url", "ui_action"})
                             for x in self.held.values() if x.role == role and x.status == "pending"],
            "live_endpoints": len([e for e in run.endpoints if not e.is_ghost_static]),
        }

    # ------------------------------------------------------------------ fine-grained browser tools

    async def snapshot(self, role: str) -> Dict[str, Any]:
        h = self._require(role)
        assert self.driver is not None
        async with h.lock:
            dom = await self.driver.extract_dom_state(h.page)
            _state, elements = h.state_mgr.create_state_from_dom(dom)
            h.elements = elements
            out = []
            for idx, el in enumerate(elements[:150]):
                item: Dict[str, Any] = {"id": idx, "kind": el.kind, "label": el.label or el.aria_label or el.title}
                if el.ui_regions:
                    item["region"] = " > ".join(el.ui_regions[-2:])
                if el.href:
                    item["href"] = el.href
                if el.row_context:
                    item["row"] = el.row_context
                if el.form_fields:
                    item["form_fields"] = [
                        {k: f.get(k) for k in ("name", "type", "label", "placeholder", "required", "pattern")
                         if f.get(k) not in (None, "", False)}
                        | ({"options": [o.get("value") for o in (f.get("options") or [])[:6]]} if f.get("options") else {})
                        for f in el.form_fields
                    ]
                danger = classify_element_heuristic(el).value
                if danger != "safe":
                    item["risk"] = danger
                out.append(item)
            return {"url": h.page.url, "title": dom.get("page_title_label", ""), "has_modal": dom.get("has_modal", False),
                    "elements": out, "note": "ids are valid until the next snapshot/navigation"}

    def _element(self, h: RoleHandle, element_id: int) -> ElementInfo:
        if not h.elements or element_id < 0 or element_id >= len(h.elements):
            raise SessionError("Unknown element id — call page_snapshot(role) first.")
        return h.elements[element_id]

    def _ctx(self, h: RoleHandle, el: Optional[ElementInfo], trigger: TriggerType, form: str = "") -> None:
        assert h.capture is not None
        name = build_human_action_name(h.page.url, el.page_title_label if el else "", [], el, is_page_load=el is None)
        h.capture.set_action_context(ActionAttributionContext(
            state_id="agent", page_url=h.page.url, element_signature=el.signature if el else "page_load",
            human_action_name=f"[agent] {name}", form_data_summary=form, trigger_type=trigger,
            allow_destructive_get=False))

    async def click(self, role: str, element_id: int) -> Dict[str, Any]:
        h = self._require(role)
        assert self.driver is not None and h.capture is not None
        async with h.lock:
            el = self._element(h, element_id)
            n0, held0 = len(h.capture.records), set(self.held)
            self._ctx(h, el, TriggerType.CLICK)
            ok = await self.driver.click_element(h.page, el, role_label=role)
            await self.driver.wait_settled(h.page, settle_ms=self.config.budget.action_settle_ms)
            return {"clicked": ok, "element": el.display_step(), "url": h.page.url,
                    "new_requests": self._new_records(h, n0), "new_held": self._new_held(held0),
                    **({} if ok else {"note": "not clicked (logout is always blocked, or element vanished)"})}

    async def fill_form(self, role: str, element_id: int, values: Dict[str, str]) -> Dict[str, Any]:
        h = self._require(role)
        assert self.driver is not None and h.capture is not None
        async with h.lock:
            el = self._element(h, element_id)
            if not el.form_fields:
                raise SessionError("This element has no form fields; use click instead.")
            filled = []
            for f in el.form_fields:
                name = str(f.get("name") or "")
                val = values.get(name) or values.get(str(f.get("label") or "")) or generate_deterministic_field_value(f)
                await h.page.evaluate("([chain, css, v]) => window.__MYTHCRAWL__.setInputByChain(chain, css, v)",
                                      [f.get("shadow_selectors", []), f.get("selector", ""), str(val)])
                filled.append(f'{f.get("label") or name}="{"***" if f.get("type") == "password" else str(val)[:40]}"')
            n0, held0 = len(h.capture.records), set(self.held)
            self._ctx(h, el, TriggerType.SUBMIT, ", ".join(filled[:6]))
            ok = await self.driver.click_element(h.page, el, role_label=role)
            await self.driver.wait_settled(h.page, settle_ms=self.config.budget.action_settle_ms)
            new = self._new_records(h, n0)
            return {"submitted": ok, "filled": filled, "url": h.page.url, "new_requests": new,
                    "new_held": self._new_held(held0),
                    "hint": "" if new else "no request was sent — the form probably rejected the values; "
                                           "take a page_snapshot to read validation messages and retry"}

    async def navigate(self, role: str, url: str) -> Dict[str, Any]:
        h = self._require(role)
        url = self._abs(url)
        self._check_scope(url)
        assert self.driver is not None and h.capture is not None
        async with h.lock:
            n0, held0 = len(h.capture.records), set(self.held)
            self._ctx(h, None, TriggerType.PAGE_LOAD)
            ok = await self.driver.navigate_safely(h.page, url)
            return {"ok": ok, "url": h.page.url, "new_requests": self._new_records(h, n0),
                    "new_held": self._new_held(held0)}

    # ------------------------------------------------------------------ direct HTTP + approval queue

    async def http_request(self, role: str, method: str, url: str, headers: Optional[Dict[str, str]] = None,
                           body: str = "") -> Dict[str, Any]:
        h = self._require(role)
        assert self.config is not None
        method = method.upper().strip()
        url = self._abs(url)
        self._check_scope(url)
        headers = dict(headers or {})
        if method not in SAFE_METHODS and self.config.write_mode != WriteMode.ACTIVE:
            hid = f"H{next(self._held_seq)}"
            self.held[hid] = HeldRequest(id=hid, role=role, method=method, url=url, headers=headers, body=body or "",
                                         source="agent", ui_action="[agent] http_request")
            return {"status": "held", "held_id": hid,
                    "message": "Write request queued, NOT sent. To send it call send_held_request(held_id, reason); "
                               "a human must approve that call."}
        async with h.lock:
            res = await self._fetch(h, method, url, headers, body or "")
            res.pop("_text", None)
            res.pop("_len", None)
            self._record_agent_request(h, method, url, res.pop("_headers"), body or "", res["status"],
                                       res["content_type"], res["body_preview"], f"[agent] {method} {urlparse(url).path}")
            return res

    def list_held(self, role: Optional[str] = None, status: str = "pending") -> Dict[str, Any]:
        items = [x for x in self.held.values() if (not role or x.role == role) and (status == "all" or x.status == status)]
        return {"held": [x.model_dump(exclude={"headers"}) | {"body": x.body[:800]} for x in items[:100]],
                "count": len(items)}

    async def send_held(self, held_id: str, reason: str = "") -> Dict[str, Any]:
        x = self.held.get(held_id)
        if x is None:
            raise SessionError(f"Unknown held id {held_id}")
        if x.status != "pending":
            raise SessionError(f"{held_id} is already {x.status}")
        h = self._require(x.role)
        self._check_scope(x.url)
        async with h.lock:
            res = await self._fetch(h, x.method, x.url, x.headers, x.body)
            res.pop("_text", None)
            res.pop("_len", None)
            self._record_agent_request(h, x.method, x.url, res.pop("_headers"), x.body, res["status"],
                                       res["content_type"], res["body_preview"],
                                       f"[đã duyệt] {x.ui_action or x.method + ' ' + urlparse(x.url).path}")
        x.status, x.reason, x.result_status = "sent", reason, res["status"]
        return {"held_id": held_id, "sent": True, **res}

    def reject_held(self, held_id: str, reason: str = "") -> Dict[str, Any]:
        x = self.held.get(held_id)
        if x is None:
            raise SessionError(f"Unknown held id {held_id}")
        x.status, x.reason = "rejected", reason
        return {"held_id": held_id, "status": "rejected"}

    # ------------------------------------------------------------------ results

    def endpoints(self, role: Optional[str] = None, contains: str = "", limit: int = 100) -> Dict[str, Any]:
        if self.config is None:
            raise SessionError("No active session. Call start_session first.")
        rows: Dict[str, Dict[str, Any]] = {}
        for label, h in self.roles.items():
            if role and label != role:
                continue
            run = finalize_role_run(self.config, h.role, h.capture, h.scanner, None, None)
            for ep in run.endpoints:
                if contains and contains.lower() not in ep.endpoint_key.lower():
                    continue
                row = rows.setdefault(ep.endpoint_key, {"endpoint": ep.endpoint_key, "roles": {}, "sample_url": ep.sample_url})
                row["roles"][label] = "map_only" if ep.is_ghost_static else ",".join(map(str, ep.http_statuses_seen)) or "held"
        items = sorted(rows.values(), key=lambda r: r["endpoint"])
        return {"count": len(items), "endpoints": items[:limit]}

    async def report(self) -> Dict[str, Any]:
        if self.config is None:
            raise SessionError("No active session. Call start_session first.")
        runs, raw = [], []
        for h in self.roles.values():
            runs.append(finalize_role_run(self.config, h.role, h.capture, h.scanner,
                                          h.run.model_copy() if h.run else None, h.engine))
            raw.extend(h.capture.records)
        report = reconcile_multi_role_runs(self.config.target_url, runs)
        report.tag_audit = audit_tags(self.config, raw)
        out_dir = Path(self.config.output_dir)
        save_reconciliation_artifacts(report, out_dir)
        excel = build_excel_report(report, raw, out_dir / "mythcrawl_report.xlsx")
        flows = self.egress.flows() if self.egress is not None else []
        egress_stats: Dict[str, Any] = {}
        for f in flows:
            s = egress_stats.setdefault(f.get("role") or "?", {"requests": 0, "blocked": 0})
            s["requests"] += 1
            s["blocked"] += 1 if f.get("blocked") else 0
        ta = report.tag_audit
        return {
            "excel": str(excel), "endpoints_total": len(report.master_catalog),
            "per_role": [{"role": r.role_label, "live_endpoints": r.coverage.live_endpoints if r.coverage else 0,
                          "map_coverage_pct": r.coverage.map_coverage_pct if r.coverage else 0} for r in runs],
            "tag_audit": {"passed": ta.passed, "in_scope": ta.total_in_scope, "missing": ta.missing_tag,
                          "wrong": ta.wrong_tag, "session_mixups": ta.session_mixups},
            "egress": egress_stats,
            "held": {s: sum(1 for x in self.held.values() if x.status == s) for s in ("pending", "sent", "rejected")},
            "bfla_candidates": len(report.bfla_candidates),
        }
