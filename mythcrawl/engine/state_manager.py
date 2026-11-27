"""State Manager: url_norm (with #hash), structural dom_hash, 3-layer human UI naming & 3-tier restore (Phase A3)."""

from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse

from playwright.async_api import BrowserContext, Page

from mythcrawl.browser.driver import BrowserDriver
from mythcrawl.config import RoleConfig
from mythcrawl.models import ActionStep, ElementInfo, State

NUMERIC_SEG_RE = re.compile(r"^\d+$")
UUID_SEG_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
OBJECTID_OR_HEX_RE = re.compile(r"^[0-9a-f]{16,}$", re.IGNORECASE)
BASE64_LONG_RE = re.compile(r"^[A-Za-z0-9_\-]{20,}$")
VOLATILE_QUERY_KEYS = {"_t", "t", "ts", "timestamp", "utm_source", "utm_medium", "utm_campaign", "nonce", "cb"}


def _is_dynamic_segment(seg: str) -> bool:
    if NUMERIC_SEG_RE.match(seg) or UUID_SEG_RE.match(seg) or OBJECTID_OR_HEX_RE.match(seg):
        return True
    if BASE64_LONG_RE.match(seg) and any(ch.isdigit() for ch in seg) and any(ch.isalpha() for ch in seg):
        return True
    return False


def extract_route_segments(url: str, normalize_ids: bool = True) -> List[str]:
    parsed = urlparse(url)
    path = parsed.path or "/"
    frag = parsed.fragment or ""
    chosen = path
    if frag.startswith("/") or frag.startswith("!/"):
        hp = frag[1:] if frag.startswith("!/") else frag
        if hp != "/" or chosen in ("", "/"):
            chosen = hp
    # Strip query from hash route if present (e.g. #/products?page=2)
    if "?" in chosen:
        chosen = chosen.split("?", 1)[0]
    out: List[str] = []
    for raw_seg in chosen.split("/"):
        seg = raw_seg.strip()
        if not seg:
            continue
        if normalize_ids and _is_dynamic_segment(seg):
            seg = "{id}"
        out.append(seg)
    return out


def normalize_url(url: str) -> str:
    """Normalize URL including SPA hash routing (#/path) while stripping volatile query params (A3)."""
    parsed = urlparse(url)
    segs = extract_route_segments(url, normalize_ids=True)
    norm_path = "/" + "/".join(segs)

    # Keep only view-affecting query params (e.g. tab=orders), normalize numeric values
    raw_query = parsed.query
    if not raw_query and "?" in (parsed.fragment or ""):
        raw_query = parsed.fragment.split("?", 1)[1]
    kept_pairs: List[Tuple[str, str]] = []
    for k, v in sorted(parse_qsl(raw_query, keep_blank_values=False)):
        kl = k.lower()
        if kl in VOLATILE_QUERY_KEYS:
            continue
        if kl in ("page", "p", "offset", "cursor", "limit", "id") or NUMERIC_SEG_RE.match(v):
            kept_pairs.append((kl, "{#}"))
        else:
            kept_pairs.append((kl, v[:32]))
    qs = urlencode(kept_pairs)
    return f"{norm_path}?{qs}" if qs else norm_path


def compute_dom_hash(elements: List[ElementInfo], has_modal: bool = False) -> str:
    """Hash interactive element signatures ONLY (never full table content) for deterministic SPA state ID (A3)."""
    structural: List[str] = []
    seen: Set[str] = set()
    for el in elements:
        # Collapse repetitive table rows (keep only row 0 and 1 in state signature)
        if el.is_table_row_action and el.row_index > 1:
            continue
        sig = el.signature
        if sig not in seen:
            seen.add(sig)
            structural.append(sig)
    structural.sort()
    payload = ("MODAL::" if has_modal else "PAGE::") + "\n".join(structural)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def compute_state_id(url_norm: str, dom_hash: str) -> str:
    raw = f"{url_norm}::{dom_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_human_action_name(
    page_url: str,
    page_title_label: str,
    click_path: List[ActionStep],
    element: Optional[ElementInfo],
    is_page_load: bool = False,
) -> str:
    """Build 3-layer human-readable UI action path for the Excel `Name` column.

    Examples:
      / > Trang chủ > page load
      / > Trang chủ > button "Tìm kiếm"
      / > Quản trị > tab "Đơn hàng" > dòng 1 button "Sửa (icon)" > popup "Cập nhật" > button "Lưu"
    """
    parts: List[str] = ["/"]
    seen_lower: Set[str] = {"/"}

    def append_part(seg: str) -> None:
        cleaned = seg.replace(">", "›").strip()
        if not cleaned:
            return
        low = cleaned.lower()
        if low not in seen_lower:
            seen_lower.add(low)
            parts.append(cleaned)

    # Layer 1: Human screen title (preferred) + clean route segment if screen title missing
    route_segs = extract_route_segments(page_url, normalize_ids=True)
    if page_title_label:
        append_part(page_title_label)
    elif route_segs:
        for seg in route_segs:
            append_part(seg)
    else:
        append_part("home")

    # Layer 2: Same-page intermediate steps from click_path (crucial for SPA tabs/modals/wizards!)
    current_norm = normalize_url(page_url)
    for step in click_path[-4:]:
        step_norm = normalize_url(step.page_url) if step.page_url else current_norm
        if step_norm == current_norm:
            step_str = step.format_human_step()
            if step_str:
                for sub in [s.strip() for s in step_str.split(">")]:
                    append_part(sub)

    if is_page_load or element is None:
        append_part("page load")
        return " > ".join(parts)

    # Layer 3: Enclosing UI regions (popup / tab / menu / form / section) + element itself
    for reg in element.ui_regions:
        append_part(reg)
    append_part(element.display_step())
    return " > ".join(parts)


class StateManager:
    """Tracks visited states, supports url_norm grouping (for Phase B3), and executes 3-tier state restoration."""

    def __init__(self, driver: BrowserDriver, role: RoleConfig, target_url: str) -> None:
        self.driver = driver
        self.role = role
        self.target_url = target_url
        self.visited: Dict[str, State] = {}
        self.states_by_url_norm: Dict[str, List[State]] = {}
        self.restore_attempts: int = 0
        self.restore_successes: int = 0

    def create_state_from_dom(
        self,
        raw_dom: dict,
        parent: Optional[State] = None,
        via_step: Optional[ActionStep] = None,
    ) -> Tuple[State, List[ElementInfo]]:
        url = raw_dom.get("url", self.target_url)
        page_title_label = raw_dom.get("page_title_label", "") or ""
        has_modal = bool(raw_dom.get("has_modal", False))
        elements = [ElementInfo.model_validate(item) for item in raw_dom.get("elements", [])]

        url_norm = normalize_url(url)
        dom_hash = compute_dom_hash(elements, has_modal=has_modal)
        state_id = compute_state_id(url_norm, dom_hash)

        click_path = list(parent.click_path) if parent else []
        if via_step is not None:
            click_path.append(via_step)

        state = State(
            id=state_id,
            url=url,
            url_norm=url_norm,
            page_title_label=page_title_label,
            dom_hash=dom_hash,
            depth=(parent.depth + 1) if parent else 0,
            parent_state_id=parent.id if parent else None,
            click_path=click_path,
            element_signatures=[e.signature for e in elements],
            has_modal=has_modal,
        )
        return state, elements

    def is_visited(self, state_id: str) -> bool:
        return state_id in self.visited

    def mark_visited(self, state: State) -> None:
        if state.id not in self.visited:
            self.visited[state.id] = state
            self.states_by_url_norm.setdefault(state.url_norm, []).append(state)

    def sibling_states_same_url(self, state: State) -> List[State]:
        return [s for s in self.states_by_url_norm.get(state.url_norm, []) if s.id != state.id]

    async def restore_state(self, context: BrowserContext, page: Page, target: State) -> bool:
        """3-Tier State Restoration (Phase A3):
        Tier 1: Close modal / page.go_back()
        Tier 2: Navigate to target.url + replay same-page click_path steps
        Tier 3: Navigate to root target_url + replay full click_path from root
        """
        self.restore_attempts += 1

        # Already on target state?
        cur_dom = await self.driver.extract_dom_state(page)
        cur_state, cur_els = self.create_state_from_dom(cur_dom)
        if cur_state.id == target.id:
            self.restore_successes += 1
            return True

        # Tier 1a: If currently inside a modal and target has no modal, click modal close or press Escape
        if cur_state.has_modal and not target.has_modal:
            close_btn = next((e for e in cur_els if e.is_modal_close), None)
            if close_btn:
                await self.driver.click_element(page, close_btn, role_label=self.role.label)
            else:
                await page.keyboard.press("Escape")
            await self.driver.wait_settled(page, settle_ms=300)
            check_dom = await self.driver.extract_dom_state(page)
            check_state, _ = self.create_state_from_dom(check_dom)
            if check_state.id == target.id:
                self.restore_successes += 1
                return True

        # Tier 1b: Browser go_back() when URL changed
        if normalize_url(page.url) != target.url_norm:
            try:
                await page.go_back(wait_until="domcontentloaded", timeout=5000)
                await self.driver.wait_settled(page, settle_ms=350)
                check_dom = await self.driver.extract_dom_state(page)
                check_state, _ = self.create_state_from_dom(check_dom)
                if check_state.id == target.id:
                    self.restore_successes += 1
                    return True
            except Exception:
                pass

        # Tier 2: Navigate directly to target.url and replay trailing steps on the same URL
        await self.driver.navigate_safely(page, target.url)
        check_dom = await self.driver.extract_dom_state(page)
        check_state, _ = self.create_state_from_dom(check_dom)
        if check_state.id == target.id:
            self.restore_successes += 1
            return True

        same_url_steps = [s for s in target.click_path if normalize_url(s.page_url) == target.url_norm]
        if same_url_steps:
            await self._replay_steps(page, same_url_steps)
            check_dom = await self.driver.extract_dom_state(page)
            check_state, _ = self.create_state_from_dom(check_dom)
            if check_state.id == target.id or check_state.url_norm == target.url_norm:
                self.restore_successes += 1
                return True

        # Tier 3: Reload from root target_url and replay entire click_path
        await self.driver.navigate_safely(page, self.target_url)
        if target.click_path:
            await self._replay_steps(page, target.click_path)
        check_dom = await self.driver.extract_dom_state(page)
        check_state, _ = self.create_state_from_dom(check_dom)
        if check_state.id == target.id or check_state.url_norm == target.url_norm:
            self.restore_successes += 1
            return True

        return False

    async def _replay_steps(self, page: Page, steps: List[ActionStep]) -> None:
        for step in steps:
            if not step.css_selector and not step.shadow_selectors:
                continue
            try:
                ok = await page.evaluate(
                    "([chain, css]) => window.__MYTHCRAWL__.clickByChain(chain, css)",
                    [step.shadow_selectors, step.css_selector],
                )
                if ok:
                    await self.driver.wait_settled(page, settle_ms=350)
            except Exception:
                break
