"""Deterministic DFS Traversal Engine with Budget Guard, Form/Search/Table/Modal/Scroll handling & Checkpoints (Phase A4)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from playwright.async_api import BrowserContext, Page

from mythcrawl.browser.driver import BrowserDriver, is_logout_element
from mythcrawl.config import CrawlerConfig, RoleConfig, WriteMode
from mythcrawl.engine.state_manager import StateManager, build_human_action_name, normalize_url
from mythcrawl.logging_utils import JsonlLogger
from mythcrawl.models import (
    ActionStep,
    DangerDecision,
    ElementInfo,
    RoleRun,
    RoundStat,
    State,
    TriggerType,
    utc_now_iso,
)
from mythcrawl.network.capture import ActionAttributionContext, NetworkCaptureManager
from mythcrawl.network.safety import classify_element_heuristic
from mythcrawl.network.static_js import StaticJsScanner
from mythcrawl.weaver.bridge import WeaverBridge


def generate_deterministic_field_value(field: Dict[str, Any]) -> str:
    """Deterministic fallback form data generator (Phase A4, zero-LLM)."""
    ftype = (field.get("type") or "text").lower()
    name_hint = " ".join(
        [str(field.get("name", "")), str(field.get("label", "")), str(field.get("placeholder", ""))]
    ).lower()
    options = field.get("options") or []

    if field.get("tag") == "select" and options:
        return str(options[0].get("value", ""))
    if ftype == "email" or "email" in name_hint:
        return "audit.user@example.local"
    if ftype == "password" or "pass" in name_hint or "mật khẩu" in name_hint:
        return "AuditPass123!"
    if ftype == "tel" or "phone" in name_hint or "sđt" in name_hint or "điện thoại" in name_hint:
        return "0901234567"
    if ftype == "url" or "website" in name_hint:
        return "https://example.local"
    if ftype == "date":
        return "2026-06-15"
    if ftype == "datetime-local":
        return "2026-06-15T10:30"
    if ftype == "number" or any(k in name_hint for k in ("price", "amount", "qty", "quantity", "số lượng", "giá", "age")):
        min_val = field.get("min")
        if min_val and str(min_val).isdigit():
            return str(max(1, int(min_val)))
        return "10"
    if ftype in ("checkbox", "radio"):
        return "on"

    # Respect simple regex patterns if present (e.g., digits-only codes)
    pat = str(field.get("pattern") or "")
    if pat:
        if re.fullmatch(r"\^?\\d\{(\d+)(,\d*)?\}\$?", pat):
            n = int(re.findall(r"\d+", pat)[0])
            return "1" * max(1, min(n, 16))
        if "[A-Z]" in pat and "[0-9]" in pat:
            return "AB1234"

    min_len = field.get("minlength") or 4
    val = "Sample Audit Text"
    if len(val) < int(min_len):
        val = val + ("x" * (int(min_len) - len(val)))
    max_len = field.get("maxlength")
    if max_len and len(val) > int(max_len):
        val = val[: int(max_len)]
    return val


class TraversalEngine:
    """Runs deterministic DFS crawl for a single role, optionally consulting WeaverBridge at narrow LLM slots."""

    def __init__(
        self,
        config: CrawlerConfig,
        role: RoleConfig,
        driver: BrowserDriver,
        capture: NetworkCaptureManager,
        logger: JsonlLogger,
        weaver: WeaverBridge,
        output_dir: Path,
        static_js_scanner: Optional[StaticJsScanner] = None,
    ) -> None:
        self.config = config
        self.role = role
        self.driver = driver
        self.capture = capture
        self.logger = logger
        self.weaver = weaver
        self.output_dir = output_dir
        self.static_js_scanner = static_js_scanner

        self.state_mgr = StateManager(driver, role, config.target_url)
        mult = role.budget_multiplier
        self.max_time = int(config.budget.max_time_seconds * mult)
        self.max_states = int(config.budget.max_states * mult)
        self.max_actions = int(config.budget.max_actions * mult)
        self.max_depth = config.budget.max_depth

        self.started_monotonic = 0.0
        self.actions_executed = 0
        self.stop_reason = "completed"
        self.unexplored_notes: List[str] = []
        self._pagination_counts: Dict[str, int] = {}
        self._table_row_counts: Dict[Tuple[str, str], int] = {}
        self._executed_global_sigs: Set[Tuple[str, str]] = set()
        self._screenshots_dir = output_dir / "screenshots" / role.label
        # Coverage loop bookkeeping
        self.coverage_rounds: List[RoundStat] = []
        self.coverage_stop_reason: str = ""
        self._seeded_norms: Set[str] = set()
        self._probed_keys: Set[str] = set()
        # Two-phase pipeline: "algorithm" (deterministic, no LLM) first, then "weaver" (AI) on what phase 1 flagged
        self.phase: str = "algorithm"
        self.ai_targets: Dict[Tuple[str, str], Tuple[State, str, str]] = {}  # (state_id, sig) -> (state, label, reason)
        self._ai_filter: Dict[str, Set[str]] = {}
        self._force_state_ids: Set[str] = set()
        self.weaver_summary: Dict[str, Any] = {"status": "chưa chạy"}

    def _check_budget(self) -> Optional[str]:
        elapsed = time.monotonic() - self.started_monotonic
        if elapsed >= self.max_time:
            return f"budget_max_time ({self.max_time}s)"
        if len(self.state_mgr.visited) >= self.max_states:
            return f"budget_max_states ({self.max_states})"
        if self.actions_executed >= self.max_actions:
            return f"budget_max_actions ({self.max_actions})"
        return None

    async def run(self, context: BrowserContext, page: Page) -> RoleRun:
        run_record = RoleRun(
            role_label=self.role.label,
            privilege_rank=self.role.privilege_rank,
            account_ref=self.role.account_ref,
        )
        self.started_monotonic = time.monotonic()
        self.logger.log("role_crawl_started", role=self.role.label, rank=self.role.privilege_rank)

        # 1. Authenticate role (temporarily allowing real login writes)
        self.capture.allow_real_writes_for_login = True
        self.capture.set_action_context(
            ActionAttributionContext(
                state_id="auth_login",
                page_url=self.config.target_url,
                element_signature="login_flow",
                human_action_name="/ > Đăng nhập > submit",
                trigger_type=TriggerType.SUBMIT,
            )
        )
        if self.role.manual_login and not Path(self.role.storage_state_path or "").exists():
            self.capture.allow_real_writes_for_login = False
            self.stop_reason = "authentication_failed"
            self.unexplored_notes.append(
                f"Role '{self.role.label}' dùng đăng nhập thủ công nhưng chưa có phiên đã lưu — chạy "
                f"`mythcrawl login -c <config> --role {self.role.label}` trước."
            )
            run_record.stop_reason = self.stop_reason
            run_record.unexplored_notes = self.unexplored_notes
            run_record.finished_at = utc_now_iso()
            return run_record
        auth_ok = await self.driver.ensure_authenticated(context, page, self.role)
        self.capture.allow_real_writes_for_login = False
        if not auth_ok:
            self.stop_reason = "authentication_failed"
            self.unexplored_notes.append(f"Role '{self.role.label}' failed deterministic authentication.")
            run_record.stop_reason = self.stop_reason
            run_record.finished_at = utc_now_iso()
            return run_record

        # 1b. Skip-login roles (SSO / MFA): prove the supplied session works before crawling
        if self.role.session_check_url:
            ok, status = await self._check_session(page)
            if not ok:
                self.stop_reason = "authentication_failed"
                msg = (f"Role '{self.role.label}': phiên/token không hợp lệ — {self.role.session_check_url} trả HTTP "
                       f"{status}. Lấy token/cookie mới hoặc chạy `mythcrawl login` lại.")
                self.unexplored_notes.append(msg)
                self.logger.log("session_check_failed", role=self.role.label, status=status, level="error")
                run_record.stop_reason = self.stop_reason
                run_record.unexplored_notes = self.unexplored_notes
                run_record.finished_at = utc_now_iso()
                return run_record

        # 2. Optional passive OpenAPI seed probe on target host
        if self.static_js_scanner and self.config.enable_static_js_scan:
            await self.static_js_scanner.probe_openapi_seeds(
                self.config.target_url,
                headers={**self.role.extra_headers, **self.config.tag_headers_for_role(self.role)},
                proxy=self.config.proxy_for_role(self.role),
            )
            await self._fetch_source_maps()

        # 3. Coverage loop: round 1 = normal crawl from entry URLs; next rounds = routes / endpoints from the
        #    static map that were not reached yet. Stop when rounds stop yielding new endpoints.
        entry_urls = list(self.role.start_urls) if self.role.start_urls else [self.config.target_url]
        await self._run_coverage_loop(context, page, entry_urls)

        # 4. Phase 2 — Weaver (AI) only on what the algorithm could not handle
        if self.config.weaver.enabled and self.config.weaver.phase == "after":
            await self.run_weaver_phase(context, page)

        # A skip-login session cannot be renewed automatically: warn loudly if it looks expired
        if self.role.login is None and self.capture.unauthorized_count >= 5:
            self.unexplored_notes.append(
                f"Role '{self.role.label}': gặp {self.capture.unauthorized_count} response 401 — token/phiên có thể đã "
                "hết hạn giữa chừng; kết quả của role này có thể thiếu."
            )

        # Finalize role run summary
        run_record.finished_at = utc_now_iso()
        run_record.stop_reason = self.stop_reason
        run_record.states_visited = len(self.state_mgr.visited)
        run_record.actions_executed = self.actions_executed
        run_record.restore_attempts = self.state_mgr.restore_attempts
        run_record.restore_successes = self.state_mgr.restore_successes
        run_record.raw_requests_count = len(self.capture.records)
        run_record.live_ids = self.capture.get_live_ids()
        run_record.unexplored_notes = self.unexplored_notes
        run_record.budget_used = {
            "elapsed_seconds": round(time.monotonic() - self.started_monotonic, 2),
            "states_visited": len(self.state_mgr.visited),
            "actions_executed": self.actions_executed,
            "restore_rate_pct": round(
                100.0 * self.state_mgr.restore_successes / max(1, self.state_mgr.restore_attempts), 1
            ),
            "out_of_scope_blocked": len(self.capture.out_of_scope_blocked),
        }
        self._log_progress(0)
        self.logger.log(
            "role_crawl_finished",
            role=self.role.label,
            stop_reason=self.stop_reason,
            states=run_record.states_visited,
            actions=run_record.actions_executed,
            raw_requests=run_record.raw_requests_count,
        )
        return run_record

    # ------------------------------------------------------------------ coverage loop

    def _endpoint_keys(self) -> Set[str]:
        return {r.endpoint_key for r in self.capture.records if r.trigger_type != TriggerType.BACKGROUND_POLLING}

    def visited_url_norms(self) -> Set[str]:
        return {st.url_norm for st in self.state_mgr.visited.values()}

    def _next_round_seeds(self) -> List[str]:
        if not (self.static_js_scanner and self.config.coverage.seed_routes_from_js):
            return []
        visited = self.visited_url_norms()
        seeds: List[str] = []
        for url in sorted(self.static_js_scanner.routes):
            norm = normalize_url(url)
            if norm in visited or norm in self._seeded_norms:
                continue
            if not self.config.is_host_in_scope(url):
                continue
            self._seeded_norms.add(norm)
            seeds.append(url)
        return seeds

    async def _probe_ghost_endpoints(self, page: Page, round_idx: int) -> int:
        """Call mapped-but-unreached GET endpoints from inside the page so the route guard tags and scopes them."""
        if not (self.static_js_scanner and self.config.coverage.probe_ghost_get):
            return 0
        done = 0
        for key, url in self.static_js_scanner.probe_candidates(self._endpoint_keys()):
            if key in self._probed_keys or len(self._probed_keys) >= self.config.coverage.max_ghost_probes:
                continue
            if self._check_budget():
                break
            self._probed_keys.add(key)
            self.capture.set_action_context(
                ActionAttributionContext(
                    state_id=f"ghost_probe_r{round_idx}",
                    page_url=page.url,
                    element_signature="ghost_probe",
                    human_action_name=f"[Gọi thử trực tiếp từ bản đồ {self.static_js_scanner.finding_source(key)}] {key}",
                    trigger_type=TriggerType.GHOST_PROBE,
                    allow_destructive_get=False,
                )
            )
            try:
                await page.evaluate(
                    "(u) => fetch(u, {credentials: 'include'}).then(r => r.status).catch(() => 0)", url
                )
                done += 1
            except Exception as exc:
                self.logger.log("ghost_probe_error", role=self.role.label, url=url, error=str(exc), level="warning")
        if done:
            await self.driver.wait_settled(page, settle_ms=self.config.budget.action_settle_ms)
        return done

    async def _check_session(self, page: Page) -> Tuple[bool, int]:
        from urllib.parse import urljoin

        url = urljoin(self.config.target_url.rstrip("/") + "/", self.role.session_check_url or "")
        self.capture.set_action_context(
            ActionAttributionContext(state_id="session_check", page_url=page.url, element_signature="session_check",
                                     human_action_name="[Kiểm tra phiên đăng nhập]", trigger_type=TriggerType.PAGE_LOAD)
        )
        try:
            status = int(await page.evaluate(
                "(u) => fetch(u, {credentials: 'include'}).then(r => r.status).catch(() => 0)", url
            ))
        except Exception:
            status = 0
        return 200 <= status < 300, status

    # ------------------------------------------------------------------ weaver (AI) phase

    def _submit_was_meaningful(self, n_records_before: int, keys_before: Set[str]) -> bool:
        """A submit counts as working if it sent a write request or reached an endpoint not seen before."""
        for rec in self.capture.records[n_records_before:]:
            if rec.trigger_type == TriggerType.BACKGROUND_POLLING:
                continue
            if rec.method != "GET" or rec.endpoint_key not in keys_before:
                return True
        return False

    def _flag_for_weaver(self, state: State, el: ElementInfo, reason: str) -> None:
        if self.phase != "algorithm":
            return
        key = (state.id, el.signature)
        # Same element reached via several URLs (e.g. "/" and "/#/home") -> one AI retry is enough
        if any(sig == el.signature for (_sid, sig) in self.ai_targets):
            return
        if key not in self.ai_targets:
            self.ai_targets[key] = (state, el.display_step(), reason)
            self.logger.log("flagged_for_weaver", role=self.role.label, element=el.display_step(), reason=reason)

    async def run_weaver_phase(self, context: BrowserContext, page: Page) -> None:
        """Phase 2: revisit exactly the spots phase 1 flagged, now with Weaver (LLM) slots enabled."""
        wcfg = self.config.weaver
        if not self.ai_targets:
            self.weaver_summary = {"status": "không cần: thuật toán không gặp chỗ nào cần AI", "targets": 0}
            return
        if not self.weaver.can_assist:
            self.weaver_summary = {
                "status": f"bỏ qua: {self.weaver.unavailable_reason()}",
                "targets": len(self.ai_targets),
            }
            return

        self.phase = "weaver"
        self.capture.phase = "weaver"
        self.weaver.paused = False
        round_idx = len(self.coverage_rounds) + 1
        self.capture.crawl_round = round_idx
        calls_before = self.weaver.calls_made + self.weaver.cache_hits

        # Phase 2 has its own budget so an exhausted phase-1 budget does not silently skip the AI pass
        phase1_stop = self.stop_reason
        self.stop_reason = "completed"
        self.started_monotonic = time.monotonic()
        self.max_time = wcfg.phase_time_seconds
        self.max_actions = self.actions_executed + wcfg.phase_max_actions
        self.max_states = len(self.state_mgr.visited) + wcfg.phase_max_actions

        seeds: Dict[str, State] = {}
        for (state_id, sig), (state, _label, _reason) in self.ai_targets.items():
            self._ai_filter.setdefault(state_id, set()).add(sig)
            self._force_state_ids.add(state_id)
            seeds[state_id] = state

        before = len(self._endpoint_keys())
        await self._explore_round(context, page, [], round_idx, seed_states=list(seeds.values()))
        self._ai_filter.clear()
        self._force_state_ids.clear()
        total = len(self._endpoint_keys())
        new = total - before
        self.coverage_rounds.append(
            RoundStat(round_index=round_idx, seeds=len(self.ai_targets), new_endpoints=new, total_endpoints=total,
                      note=f"Weaver (AI): thử lại {len(self.ai_targets)} chỗ thuật toán đánh dấu")
        )
        self.weaver_summary = {
            "status": "đã chạy",
            "targets": len(self.ai_targets),
            "new_endpoints": new,
            "llm_calls": self.weaver.calls_made + self.weaver.cache_hits - calls_before,
            "stop": self.stop_reason,
        }
        self.logger.log("weaver_phase_finished", role=self.role.label, **self.weaver_summary)
        if self.stop_reason == "completed":
            self.stop_reason = phase1_stop

    async def _fetch_source_maps(self) -> None:
        if not self.static_js_scanner or not self.config.enable_static_js_scan:
            return
        added = await self.static_js_scanner.fetch_source_maps_http(
            headers={**self.role.extra_headers, **self.config.tag_headers_for_role(self.role)},
            proxy=self.config.proxy_for_role(self.role),
        )
        if added:
            self.logger.log("source_map_endpoints", role=self.role.label, count=len(added))

    async def _run_coverage_loop(self, context: BrowserContext, page: Page, entry_urls: List[str]) -> None:
        cov = self.config.coverage
        before = len(self._endpoint_keys())
        self.capture.crawl_round = 1
        await self._explore_round(context, page, entry_urls, 1)
        total = len(self._endpoint_keys())
        self.coverage_rounds.append(
            RoundStat(round_index=1, seeds=len(entry_urls), new_endpoints=total - before, total_endpoints=total,
                      note="crawl từ URL bắt đầu")
        )
        if not cov.enabled or cov.max_rounds <= 1:
            self.coverage_stop_reason = "coverage_loop_disabled"
            return
        if self.stop_reason != "completed":
            self.coverage_stop_reason = self.stop_reason
            return

        stable = 0
        self.coverage_stop_reason = f"max_rounds ({cov.max_rounds})"
        for round_idx in range(2, cov.max_rounds + 1):
            self.capture.crawl_round = round_idx
            before = len(self._endpoint_keys())
            await self._fetch_source_maps()  # lazy-loaded chunks seen in the previous round
            seeds = self._next_round_seeds()
            probes = await self._probe_ghost_endpoints(page, round_idx)
            if not seeds and not probes:
                self.coverage_stop_reason = "no_new_seeds (bản đồ không còn route/API nào chưa thử)"
                break
            if seeds:
                await self._explore_round(context, page, seeds, round_idx)
            total = len(self._endpoint_keys())
            new = total - before
            self.coverage_rounds.append(
                RoundStat(round_index=round_idx, seeds=len(seeds) + probes, new_endpoints=new, total_endpoints=total,
                          note=f"{len(seeds)} route từ bản đồ JS, {probes} API gọi thử")
            )
            self.logger.log("coverage_round_finished", role=self.role.label, round=round_idx, seeds=len(seeds),
                            probes=probes, new_endpoints=new, total_endpoints=total)
            if self.stop_reason != "completed":
                self.coverage_stop_reason = self.stop_reason
                break
            if new == 0:
                stable += 1
                if stable >= cov.stable_rounds:
                    self.coverage_stop_reason = f"stable ({stable} vòng liên tiếp không có API mới)"
                    break
            else:
                stable = 0

    async def _explore_round(
        self,
        context: BrowserContext,
        page: Page,
        entry_urls: List[str],
        round_idx: int,
        seed_states: Optional[List[State]] = None,
    ) -> None:
        frontier: List[State] = list(seed_states or [])
        # 3. Navigate to entry URL(s) and measure baseline background polling

        for idx, start_url in enumerate(entry_urls):
            self.capture.set_action_context(
                ActionAttributionContext(
                    state_id=f"entry_{idx}",
                    page_url=start_url,
                    element_signature="page_load",
                    human_action_name=build_human_action_name(start_url, "", [], None, is_page_load=True)
                    + (" [route từ bản đồ JS]" if round_idx > 1 else ""),
                    trigger_type=TriggerType.PAGE_LOAD,
                )
            )
            await self.driver.navigate_safely(page, start_url)
            if idx == 0 and round_idx == 1 and self.config.budget.baseline_polling_seconds > 0:
                self.capture.begin_baseline_window()
                await page.wait_for_timeout(int(self.config.budget.baseline_polling_seconds * 1000))
                self.capture.end_baseline_window()

            raw_dom = await self.driver.extract_dom_state(page)
            root_state, _ = self.state_mgr.create_state_from_dom(raw_dom)
            if round_idx > 1:
                # Unknown SPA routes usually fall back to an already-explored screen: don't re-crawl it
                known_hashes = {st.dom_hash for st in self.state_mgr.visited.values()}
                if root_state.dom_hash in known_hashes:
                    self.logger.log("route_seed_duplicate_screen", role=self.role.label, url=start_url)
                    continue
            if not self.state_mgr.is_visited(root_state.id):
                frontier.append(root_state)

        # 4. Main Deterministic DFS Loop (Stack)
        while frontier:
            budget_hit = self._check_budget()
            if budget_hit:
                self.stop_reason = budget_hit
                break

            state = frontier.pop()
            if self.state_mgr.is_visited(state.id) and state.id not in self._force_state_ids:
                continue
            self._force_state_ids.discard(state.id)
            if state.depth > self.max_depth:
                continue

            # Restore browser to `state` if needed (use clean page_load context so restore never inherits prior click/form!)
            self.capture.set_action_context(
                ActionAttributionContext(
                    state_id=state.id,
                    page_url=state.url,
                    page_title_label=state.page_title_label,
                    element_signature="page_load",
                    human_action_name=build_human_action_name(
                        state.url, state.page_title_label, [], None, is_page_load=True
                    ),
                    trigger_type=TriggerType.PAGE_LOAD,
                )
            )
            restored = await self.state_mgr.restore_state(context, page, state)
            if not restored:
                self.unexplored_notes.append(f"Could not restore state {state.id} ({state.url_norm})")
                continue

            self.state_mgr.mark_visited(state)
            self._save_checkpoint(frontier)
            self._log_progress(len(frontier))

            raw_dom = await self.driver.extract_dom_state(page)
            _, elements = self.state_mgr.create_state_from_dom(raw_dom, parent=None)
            elements = await self._enrich_icon_labels(page, elements)

            # Handle infinite scroll once per state if configured
            if self.config.budget.max_scroll_steps > 0 and not state.has_modal:
                await self._try_infinite_scroll(page, state)

            # Explore interactive elements in deterministic visual order
            i = 0
            explored_in_state: Set[str] = set()
            while i < len(elements):
                budget_hit = self._check_budget()
                if budget_hit:
                    self.stop_reason = budget_hit
                    break

                el = elements[i]
                i += 1

                # Weaver phase: on a flagged state only re-try the flagged elements
                ai_only = self._ai_filter.get(state.id)
                if ai_only is not None and el.signature not in ai_only:
                    continue
                if el.signature in explored_in_state:
                    continue
                if el.is_modal_close:
                    continue
                if is_logout_element(el):
                    self.logger.log("logout_skipped_a6", role=self.role.label, label=el.label)
                    continue

                # Skip external links, OS scheme links (tel:/mailto:/javascript:), and binary file downloads
                href_low = (el.href or "").strip().lower()
                if href_low:
                    if href_low.startswith(("mailto:", "tel:", "sms:", "javascript:", "blob:", "data:")):
                        continue
                    if re.search(r"\.(pdf|docx?|xlsx?|pptx?|zip|rar|7z|mp4|mp3|apk|exe)(\?|$)", href_low):
                        continue
                    if href_low.startswith(("http://", "https://")) and not self.config.is_host_in_scope(el.href):
                        continue

                # Pagination cap (A4)
                if el.is_pagination:
                    p_cnt = self._pagination_counts.get(state.url_norm, 0)
                    if p_cnt >= self.config.budget.max_pagination_pages:
                        continue
                    self._pagination_counts[state.url_norm] = p_cnt + 1

                # Table row representative sampling cap (A4)
                if el.is_table_row_action and el.table_key:
                    row_bucket_key = (state.url_norm, el.table_key)
                    if el.row_index >= self.config.budget.max_table_rows:
                        continue
                    self._table_row_counts[row_bucket_key] = self._table_row_counts.get(row_bucket_key, 0) + 1

                # Avoid endlessly clicking identical nav bar items across every sub-page
                if ai_only is None and (state.url_norm, el.signature) in self._executed_global_sigs:
                    continue

                # Safety evaluation (A6 + optional B1 classify_element)
                heuristic_decision = classify_element_heuristic(el)
                decision = heuristic_decision
                if decision == DangerDecision.UNKNOWN:
                    decision = await self.weaver.classify_element(
                        el=el,
                        page_title=state.page_title_label,
                        page_url=state.url_norm,
                    )

                if decision == DangerDecision.DANGEROUS and self.config.write_mode != WriteMode.CAPTURE_ONLY:
                    self.logger.log(
                        "dangerous_element_skipped",
                        role=self.role.label,
                        label=el.label,
                        write_mode=self.config.write_mode.value,
                    )
                    explored_in_state.add(el.signature)
                    if heuristic_decision == DangerDecision.UNKNOWN:
                        self._flag_for_weaver(state, el, "Nút chưa rõ nghĩa, thuật toán bỏ qua cho an toàn")
                    continue

                explored_in_state.add(el.signature)
                self._executed_global_sigs.add((state.url_norm, el.signature))

                # Build clear human-readable UI action path BEFORE executing click/submit
                human_name = build_human_action_name(
                    page_url=state.url,
                    page_title_label=el.page_title_label or state.page_title_label,
                    click_path=state.click_path,
                    element=el,
                    is_page_load=False,
                )
                shot_path = ""
                if self.config.capture_screenshots:
                    shot_file = self._screenshots_dir / f"step_{self.actions_executed + 1:04d}.png"
                    shot_path = await self.driver.capture_spotlight_screenshot(page, el, shot_file, caption=el.label or el.kind)

                # Fill form or search input if applicable
                form_data_summary = ""
                trigger_type = TriggerType.CLICK
                if el.kind == "search":
                    trigger_type = TriggerType.SEARCH
                    kw = self.config.search_keywords[0] if self.config.search_keywords else "test"
                    form_data_summary = f'{el.label or "search"}="{kw}"'
                elif el.kind == "select":
                    trigger_type = TriggerType.SELECT
                elif el.form_fields:
                    trigger_type = TriggerType.SUBMIT
                    form_data_summary = await self._fill_form_fields(page, el, state)

                step = ActionStep(
                    step_index=len(state.click_path) + 1,
                    page_url=state.url,
                    page_title_label=state.page_title_label,
                    element_signature=el.signature,
                    css_selector=el.css_selector,
                    shadow_selectors=el.shadow_selectors,
                    kind=el.kind,
                    label=el.label,
                    ui_regions=el.ui_regions,
                    row_context=el.row_context,
                    input_summary=form_data_summary,
                )

                self.capture.reset_401_flag()
                self.capture.set_action_context(
                    ActionAttributionContext(
                        state_id=state.id,
                        page_url=state.url,
                        page_title_label=state.page_title_label,
                        element_signature=el.signature,
                        human_action_name=human_name,
                        action_trail=[s.format_human_step() for s in state.click_path] + [step.format_human_step()],
                        form_data_summary=form_data_summary,
                        trigger_type=trigger_type,
                        screenshot_path=shot_path,
                        allow_destructive_get=(decision != DangerDecision.DANGEROUS),
                    )
                )

                # Snapshot so we can tell whether a form submit produced anything meaningful (polling noise ignored)
                if trigger_type == TriggerType.SUBMIT:
                    n_records_before = len(self.capture.records)
                    keys_before = self._endpoint_keys()

                # Execute the UI interaction & re-extract with full error isolation per element
                try:
                    executed = await self._execute_interaction(page, el, trigger_type)
                    if not executed:
                        continue
                    self.actions_executed += 1
                    await self.driver.wait_settled(page, settle_ms=self.config.budget.action_settle_ms)

                    if trigger_type == TriggerType.SUBMIT and not self._submit_was_meaningful(
                        n_records_before, keys_before
                    ):
                        self._flag_for_weaver(
                            state, el, "Form không sinh request (dữ liệu tự sinh có thể không qua validate)"
                        )

                    # Recover immediately if a redirect landed on an error/out-of-scope page
                    if (page.url or "").startswith(("chrome-error://", "about:blank")) or (
                        (page.url or "").startswith(("http://", "https://"))
                        and not self.config.is_host_in_scope(page.url)
                    ):
                        await self.state_mgr.restore_state(context, page, state)
                        continue

                    # Check session loss (401 or unexpected redirect to login) -> auto-relogin (A1)
                    if await self.driver.detect_session_lost(context, page, self.role, self.capture.saw_401_since_reset):
                        self.logger.log("session_lost_detected", role=self.role.label, url=page.url)
                        self.capture.allow_real_writes_for_login = True
                        relogin_ok = await self.driver.perform_login(context, page, self.role)
                        self.capture.allow_real_writes_for_login = False
                        if relogin_ok:
                            await self.driver.save_storage_state(context, self.role)
                            await self.state_mgr.restore_state(context, page, state)
                        continue

                    # Re-extract DOM to detect dropdown expansion, modal, tab change, or navigation
                    after_dom = await self.driver.extract_dom_state(page)
                    next_state, after_elements = self.state_mgr.create_state_from_dom(after_dom, parent=state, via_step=step)

                    # Re-attribute GET page_load requests cleanly if URL route changed
                    if next_state.url_norm != state.url_norm:
                        self._reattribute_post_navigation_loads(
                            state_id=next_state.id,
                            new_url=next_state.url,
                            new_title=next_state.page_title_label,
                            from_step=step,
                        )

                    # Dropdown / accordion revealed new elements on same URL without modal -> splice right in order (A2)
                    if el.is_dropdown_trigger and next_state.url_norm == state.url_norm and not next_state.has_modal:
                        existing_sigs = {e.signature for e in elements}
                        newly_revealed = [ae for ae in after_elements if ae.signature not in existing_sigs]
                        if newly_revealed:
                            elements[i:i] = newly_revealed
                            continue

                    # New state discovered -> push onto DFS stack & restore parent state to finish siblings
                    if next_state.id != state.id and not self.state_mgr.is_visited(next_state.id):
                        same_semantic = await self._check_semantic_duplicate(next_state)
                        if not same_semantic and next_state.depth <= self.max_depth:
                            frontier.append(next_state)

                    if next_state.id != state.id:
                        self.capture.set_action_context(
                            ActionAttributionContext(
                                state_id=state.id,
                                page_url=state.url,
                                page_title_label=state.page_title_label,
                                element_signature="page_load",
                                human_action_name=build_human_action_name(
                                    state.url, state.page_title_label, [], None, is_page_load=True
                                ),
                                trigger_type=TriggerType.PAGE_LOAD,
                            )
                        )
                        await self.state_mgr.restore_state(context, page, state)
                except Exception as exc:
                    self.logger.log(
                        "action_step_error",
                        role=self.role.label,
                        level="warning",
                        label=el.label,
                        selector=el.css_selector,
                        error=str(exc),
                    )
                    try:
                        await self.state_mgr.restore_state(context, page, state)
                    except Exception:
                        pass

            if self.stop_reason != "completed":
                break


    async def _enrich_icon_labels(self, page: Page, elements: List[ElementInfo]) -> List[ElementInfo]:
        """Optional B1b slot: ask AI to name completely unlabelled icon-only buttons."""
        for el in elements:
            if el.is_icon_only and not el.label:
                inferred = await self.weaver.name_icon_element(el)
                if inferred:
                    el.label = inferred
        return elements

    async def _fill_form_fields(self, page: Page, el: ElementInfo, state: State) -> str:
        """Fill form inputs via WeaverBridge (B2) when enabled, falling back to deterministic generator."""
        values_map = await self.weaver.generate_form_data(
            form_fields=el.form_fields,
            page_title=state.page_title_label,
            submit_label=el.label,
        )
        filled_pairs: List[str] = []
        for field in el.form_fields:
            fname = str(field.get("name") or "")
            val = values_map.get(fname) if values_map else None
            if val is None or val == "":
                val = generate_deterministic_field_value(field)
            ok = await page.evaluate(
                "([chain, css, v]) => window.__MYTHCRAWL__.setInputByChain(chain, css, v)",
                [field.get("shadow_selectors", []), field.get("selector", ""), str(val)],
            )
            if ok:
                disp_key = field.get("label") or fname
                # Mask passwords in Excel output
                disp_val = "***" if (field.get("type") == "password") else str(val)[:32]
                filled_pairs.append(f'{disp_key}="{disp_val}"')
        return ", ".join(filled_pairs[:6])

    async def _execute_interaction(self, page: Page, el: ElementInfo, trigger_type: TriggerType) -> bool:
        if trigger_type == TriggerType.SEARCH:
            kw = self.config.search_keywords[0] if self.config.search_keywords else "test"
            try:
                loc = page.locator(el.css_selector).first
                if await loc.is_visible(timeout=1200):
                    await loc.fill(kw)
                    await loc.press("Enter")
                    return True
            except Exception:
                return False

        if trigger_type == TriggerType.SELECT:
            try:
                loc = page.locator(el.css_selector).first
                if await loc.is_visible(timeout=1200):
                    opts = await loc.evaluate(
                        "(s) => Array.from(s.options).filter(o => !o.disabled && o.value).map(o => o.value)"
                    )
                    if opts:
                        target_val = opts[1] if len(opts) > 1 else opts[0]
                        await loc.select_option(target_val)
                        return True
            except Exception:
                return False

        return await self.driver.click_element(page, el, role_label=self.role.label)

    async def _try_infinite_scroll(self, page: Page, state: State) -> None:
        """Scroll incrementally until no new requests appear or max_scroll_steps reached (A4)."""
        try:
            scroll_height = await page.evaluate("() => document.documentElement.scrollHeight")
            client_height = await page.evaluate("() => window.innerHeight")
            if scroll_height <= client_height + 120:
                return
        except Exception:
            return

        for step_idx in range(self.config.budget.max_scroll_steps):
            self.capture.set_action_context(
                ActionAttributionContext(
                    state_id=state.id,
                    page_url=state.url,
                    page_title_label=state.page_title_label,
                    element_signature=f"scroll_step_{step_idx + 1}",
                    human_action_name=build_human_action_name(
                        state.url, state.page_title_label, state.click_path, None, is_page_load=False
                    ).replace("> page load", f"> cuộn trang (lần {step_idx + 1})"),
                    trigger_type=TriggerType.SCROLL,
                )
            )
            await page.evaluate("() => window.scrollBy(0, window.innerHeight * 0.85)")
            await page.wait_for_timeout(350)
            if self.capture.new_requests_since_action() == 0:
                break
        await page.evaluate("() => window.scrollTo(0, 0)")

    def _reattribute_post_navigation_loads(
        self,
        state_id: str,
        new_url: str,
        new_title: str,
        from_step: ActionStep,
    ) -> None:
        """Tag GET requests fired right after a route change clearly as `page load` of the new page."""
        new_page_load_name = build_human_action_name(new_url, new_title, [], None, is_page_load=True)
        via_hint = from_step.format_human_step()
        if via_hint:
            new_page_load_name = f"{new_page_load_name} (từ {via_hint})"
        for rec in reversed(self.capture.records[-15:]):
            if rec.source_element_signature != from_step.element_signature:
                break
            if rec.method == "GET" and rec.trigger_type == TriggerType.CLICK:
                rec.trigger_type = TriggerType.PAGE_LOAD
                rec.human_action_name = new_page_load_name
                rec.source_page_url = new_url
                rec.source_state_id = state_id

    async def _check_semantic_duplicate(self, candidate: State) -> bool:
        """Optional B3 slot: only invoked when url_norm matches an already-visited state with different dom_hash."""
        siblings = self.state_mgr.sibling_states_same_url(candidate)
        if not siblings:
            return False
        return await self.weaver.is_same_state(candidate, siblings[0])

    def _save_checkpoint(self, frontier: List[State]) -> None:
        ckpt_path = self.output_dir / f"checkpoint_{self.role.label}.json"
        ckpt_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "role": self.role.label,
            "updated_at": utc_now_iso(),
            "states_visited": len(self.state_mgr.visited),
            "frontier_size": len(frontier),
            "actions_executed": self.actions_executed,
            "visited_ids": list(self.state_mgr.visited.keys()),
        }
        ckpt_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def _log_progress(self, frontier_size: int) -> None:
        unique_eps = {r.endpoint_key for r in self.capture.records}
        self.logger.progress(
            role=self.role.label,
            elapsed_sec=time.monotonic() - self.started_monotonic,
            states_visited=len(self.state_mgr.visited),
            frontier_size=frontier_size,
            actions_executed=self.actions_executed,
            unique_endpoints=len(unique_eps),
        )
