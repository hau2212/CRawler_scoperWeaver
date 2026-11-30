"""Playwright async browser driver with fixed viewport, per-role storage_state, relogin & Layer-1 logout block (Phase A1)."""

from __future__ import annotations

import asyncio
import re
import time
import weakref
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple
from urllib.parse import urlparse

from playwright.async_api import (
    Browser,
    BrowserContext,
    Dialog,
    Page,
    Playwright,
    async_playwright,
)

from mythcrawl.config import CrawlerConfig, LoginConfig, RoleConfig
from mythcrawl.logging_utils import JsonlLogger
from mythcrawl.models import ElementInfo
from mythcrawl.sensor import load_dom_sensor_script

# Layer-1 driver-level logout guard (A1) — never click logout under any write_mode
# Boundaries include URL punctuation so hrefs like /Account/Logout.aspx, Default.aspx?act=logout, /DangXuat match.
LOGOUT_PATTERN = re.compile(
    r"(^|[\s\-_/.?&=#'\"(])("
    r"logout|log[\s\-_]?out|log[\s\-_]?off|sign[\s\-_]?out|sign[\s\-_]?off|"
    r"đăng[\s\-_]?xuất|dang[\s\-_]?xuat|thoát[\s\-_]?tài[\s\-_]?khoản|thoat[\s\-_]?tai[\s\-_]?khoan"
    r")($|[\s\-_/.?&=#'\")])",
    re.IGNORECASE,
)


def is_logout_element(el: ElementInfo) -> bool:
    haystack = " ".join([el.label, el.aria_label, el.title, el.href, el.css_selector])
    return bool(LOGOUT_PATTERN.search(haystack))


class BrowserDriver:
    """Manages Playwright browser lifecycle, fixed viewport, and authenticated role contexts."""

    def __init__(self, config: CrawlerConfig, logger: JsonlLogger) -> None:
        self.config = config
        self.logger = logger
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._sensor_script = load_dom_sensor_script()
        # Diagnostics for the last failed login per role (shown to the user / agent)
        self.last_login_error: dict[str, str] = {}
        self.last_login_screenshot: dict[str, str] = {}
        self.last_dialog: dict[str, str] = {}
        # page -> {request: start time} of requests that can still change what the page shows
        self._inflight: "weakref.WeakKeyDictionary[Page, dict]" = weakref.WeakKeyDictionary()

    async def start(self) -> None:
        self._playwright = await async_playwright().start()
        self._browser = await self._launch_browser()
        self.logger.log(
            "browser_started",
            headless=self.config.headless,
            viewport=self.config.viewport.model_dump(),
        )

    async def _launch_browser(self) -> Browser:
        assert self._playwright is not None
        channel = (self.config.browser_channel or "auto").lower()
        launch_args = ["--disable-blink-features=AutomationControlled"]

        if channel == "chromium":
            return await self._playwright.chromium.launch(headless=self.config.headless, args=launch_args)
        if channel in ("chrome", "msedge"):
            return await self._playwright.chromium.launch(
                headless=self.config.headless, channel=channel, args=launch_args
            )

        # Auto mode: prefer bundled chromium, fallback to installed chrome / msedge on Windows
        errors: List[str] = []
        for candidate in (None, "chrome", "msedge"):
            try:
                kwargs: dict[str, Any] = {"headless": self.config.headless, "args": launch_args}
                if candidate:
                    kwargs["channel"] = candidate
                browser = await self._playwright.chromium.launch(**kwargs)
                self.logger.log("browser_channel_selected", channel=candidate or "bundled_chromium")
                return browser
            except Exception as exc:
                errors.append(f"{candidate or 'bundled'}: {exc}")
        raise RuntimeError("Could not launch any Chromium browser: " + " | ".join(errors))

    async def close(self) -> None:
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

    async def create_role_context(
        self,
        role: RoleConfig,
        load_existing_state: bool = True,
    ) -> Tuple[BrowserContext, Page]:
        assert self._browser is not None
        context_kwargs: dict[str, Any] = {
            "viewport": {
                "width": self.config.viewport.width,
                "height": self.config.viewport.height,
            },
            "ignore_https_errors": True,
            # Service workers can issue requests that bypass context.route -> untagged traffic. Block them.
            "service_workers": "block",
        }
        proxy = self.config.proxy_for_role(role)
        if proxy:
            # Every request of this role leaves through its own proxy (e.g. Burp) AFTER being tagged by the route guard
            # "<-loopback>" stops Chromium from silently bypassing the proxy for localhost / 127.0.0.1 targets
            context_kwargs["proxy"] = {"server": proxy, "bypass": "<-loopback>"}
        # NOTE: role.extra_headers (e.g. a JWT) are injected by the route guard on IN-SCOPE requests only,
        # so a token is never sent to third-party hosts.

        state_path = Path(role.storage_state_path) if role.storage_state_path else None
        if load_existing_state and state_path and state_path.exists():
            context_kwargs["storage_state"] = str(state_path)

        context = await self._browser.new_context(**context_kwargs)
        await context.add_init_script(self._sensor_script)
        await context.add_init_script(_MUTATION_CLOCK_JS)
        if role.local_storage or role.session_storage:
            await context.add_init_script(self._storage_seed_script(role))

        if role.cookies:
            parsed = urlparse(self.config.target_url)
            cookie_objs = []
            for item in role.cookies:
                cookie_objs.append(
                    {
                        "name": item["name"],
                        "value": item["value"],
                        "domain": item.get("domain", parsed.hostname or "127.0.0.1"),
                        "path": item.get("path", "/"),
                    }
                )
            await context.add_cookies(cookie_objs)

        page = await context.new_page()
        page.set_default_timeout(12000)
        page.on("dialog", lambda d: asyncio.create_task(self._handle_native_dialog(d, role.label)))
        # Prevent stray target="_blank" tabs from piling up or stealing focus on real websites
        context.on(
            "page",
            lambda p: asyncio.create_task(self._close_stray_popup_tab(p, role.label)) if p != page else None,
        )
        return context, page

    def _storage_seed_script(self, role: RoleConfig) -> str:
        """Seed web storage on the target origin before the app's own scripts run (only keys that are missing,
        so a token the app refreshes itself is not overwritten)."""
        import json as _json

        parsed = urlparse(self.config.target_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        return (
            "(() => { try { if (location.origin !== %s) return;"
            " const seed = (store, items) => { for (const [k, v] of Object.entries(items)) {"
            " if (store.getItem(k) === null) store.setItem(k, v); } };"
            " seed(window.localStorage, %s); seed(window.sessionStorage, %s); } catch (e) {} })();"
            % (_json.dumps(origin), _json.dumps(role.local_storage), _json.dumps(role.session_storage))
        )

    async def _close_stray_popup_tab(self, popup_page: Page, role_label: str) -> None:
        try:
            self.logger.log("stray_tab_closed", role=role_label, url=popup_page.url)
            await popup_page.close()
        except Exception:
            pass

    async def _handle_native_dialog(self, dialog: Dialog, role_label: str) -> None:
        """Auto-dismiss native alert/confirm/beforeunload so browser never hangs (Phase A6)."""
        try:
            self.logger.log(
                "native_dialog_intercepted",
                role=role_label,
                dialog_type=dialog.type,
                message=dialog.message[:200],
            )
            self.last_dialog[role_label] = dialog.message[:300]
            await dialog.dismiss()
        except Exception:
            pass

    async def ensure_authenticated(
        self,
        context: BrowserContext,
        page: Page,
        role: RoleConfig,
        llm_auth_helper: Optional[Callable[..., Any]] = None,
    ) -> bool:
        """Verify session or perform deterministic login (Phase A1) and save storage_state."""
        if role.login is None:
            await self.navigate_safely(page, self.config.target_url)
            await self.save_storage_state(context, role)
            return True

        # Check if restored storage_state is already authenticated
        if role.storage_state_path and Path(role.storage_state_path).exists():
            await self.navigate_safely(page, self.config.target_url)
            if await self.is_logged_in(context, page, role.login):
                self.logger.log("session_reused", role=role.label)
                return True

        ok = await self.perform_login(context, page, role)
        if not ok and llm_auth_helper is not None:
            self.logger.log("login_escalated_to_llm", role=role.label)
            ok = await llm_auth_helper(context, page, role)
        if ok:
            await self.save_storage_state(context, role)
        return ok

    async def perform_login(self, context: BrowserContext, page: Page, role: RoleConfig) -> bool:
        login = role.login
        if login is None:
            return True
        login_url = login.login_url or self.config.target_url
        self.logger.log("login_started", role=role.label, login_url=login_url)
        self.last_login_error.pop(role.label, None)
        self.last_login_screenshot.pop(role.label, None)
        self.last_dialog.pop(role.label, None)
        await self.navigate_safely(page, login_url)

        for sel in login.pre_click_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=2000):
                    await loc.click()
                    await page.wait_for_timeout(300)
            except Exception:
                pass

        user_loc = page.locator(login.username_selector).first
        pass_loc = page.locator(login.password_selector).first
        submit_loc = page.locator(login.submit_selector).first
        step = "ô username"
        try:
            await user_loc.wait_for(state="visible", timeout=10000)
            if login.username is not None:
                await user_loc.fill(login.username)
            step = "ô mật khẩu"
            if login.password is not None:
                await pass_loc.wait_for(state="visible", timeout=5000)
                await pass_loc.fill(login.password)
            step = "nút đăng nhập"
            await submit_loc.wait_for(state="visible", timeout=5000)
            await submit_loc.click()
            await self.wait_settled(page, settle_ms=800)
        except Exception as exc:
            selector = {"ô username": login.username_selector, "ô mật khẩu": login.password_selector,
                        "nút đăng nhập": login.submit_selector}[step]
            await self._login_failure(page, role, f"không thấy {step} (selector `{selector}`) trên {page.url}")
            self.logger.log("login_failed", role=role.label, level="error", error=str(exc)[:300])
            return False

        # Wait for the post-login transition (slow portals / proxy chains)
        waited = 0
        while waited <= login.wait_after_submit_ms:
            if await self.is_logged_in(context, page, login):
                self.logger.log("login_succeeded", role=role.label, url=page.url)
                return True
            await page.wait_for_timeout(500)
            waited += 500

        marker = login.success_marker_selector or login.success_cookie_name or login.success_storage_key or (
            f"URL không còn chứa '{login.success_url_not_contains}'")
        await self._login_failure(
            page, role, f"đã bấm đăng nhập, sau {login.wait_after_submit_ms // 1000}s vẫn chưa thấy dấu hiệu "
                        f"đăng nhập ({marker}); đang ở {page.url}")
        self.logger.log("login_marker_missing", role=role.label, level="warning", url=page.url)
        return False

    async def _login_failure(self, page: Page, role: RoleConfig, reason: str) -> None:
        """Collect what a human would look at: on-page error text, native dialog, screenshot."""
        parts = [reason]
        try:
            text = await page.evaluate(
                r"""() => {
                    const sel = ['.modal.in', '.modal.show', '.modal[style*="block"]', '[role=alert]', '.alert',
                                 '.validation-summary-errors', '.field-validation-error', '.error', '.text-danger',
                                 '[class*=error]', '[class*=message]', '[id*=Message]', '[id*=Error]', '[id*=lbl]'];
                    const seen = new Set(), out = [];
                    for (const s of sel) for (const el of document.querySelectorAll(s)) {
                        const r = el.getBoundingClientRect();
                        if (!r.width || !r.height) continue;
                        const t = (el.innerText || '').trim().replace(/\s+/g, ' ');
                        if (t && t.length < 300 && !seen.has(t)) { seen.add(t); out.push(t); }
                    }
                    return out.slice(0, 3).join(' | ');
                }"""
            )
            if text:
                parts.append(f"trang báo: \"{text[:300]}\"")
        except Exception:
            pass
        try:
            body = (await page.inner_text("body", timeout=2000))[:2000]
            if "dropped by Burp extension" in body or ("Burp Suite" in body and "Error" in body):
                parts.insert(0, "BURP CHẶN REQUEST: một extension trong Burp đã giữ/drop request đăng nhập "
                                "(vd 'Action Intercept' của JCrawl) — cho phép host/đường dẫn đăng nhập trong "
                                "extension đó hoặc tắt nó khi chạy MythCrawl")
        except Exception:
            pass
        if self.last_dialog.get(role.label):
            parts.append(f"hộp thoại: \"{self.last_dialog[role.label][:200]}\"")
        try:
            out = Path(self.config.output_dir) / f"login_fail_{role.label}.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(out), full_page=False)
            self.last_login_screenshot[role.label] = str(out)
        except Exception:
            pass
        self.last_login_error[role.label] = "; ".join(parts)

    async def is_logged_in(self, context: BrowserContext, page: Page, login: LoginConfig) -> bool:
        # 1. Check DOM marker if specified
        if login.success_marker_selector:
            try:
                if await page.locator(login.success_marker_selector).first.is_visible(timeout=500):
                    return True
            except Exception:
                pass

        # 2. Check cookie marker if specified
        if login.success_cookie_name:
            cookies = await context.cookies()
            if any(c.get("name") == login.success_cookie_name and c.get("value") for c in cookies):
                return True

        # 3. Check localStorage / sessionStorage token marker
        if login.success_storage_key:
            try:
                val = await page.evaluate(
                    "(k) => window.localStorage.getItem(k) || window.sessionStorage.getItem(k)",
                    login.success_storage_key,
                )
                if val:
                    return True
            except Exception:
                pass

        # 4. Fallback URL check if no explicit DOM/cookie/storage marker configured
        if (
            not login.success_marker_selector
            and not login.success_cookie_name
            and not login.success_storage_key
            and login.success_url_not_contains
        ):
            return login.success_url_not_contains.lower() not in page.url.lower()

        return False

    async def detect_session_lost(self, context: BrowserContext, page: Page, role: RoleConfig, saw_401: bool) -> bool:
        if role.login is None:
            return False
        if saw_401:
            return True
        if role.login.success_url_not_contains and role.login.success_url_not_contains.lower() in page.url.lower():
            return True
        if role.login.success_marker_selector or role.login.success_cookie_name or role.login.success_storage_key:
            return not await self.is_logged_in(context, page, role.login)
        return False

    async def save_storage_state(self, context: BrowserContext, role: RoleConfig) -> None:
        if not role.storage_state_path:
            return
        path = Path(role.storage_state_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        await context.storage_state(path=str(path))

    async def navigate_safely(self, page: Page, url: str) -> bool:
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=15000)
            await self.wait_settled(page, settle_ms=self.config.budget.action_settle_ms)
            return True
        except Exception as exc:
            self.logger.log("navigate_error", level="warning", url=url, error=str(exc))
            return False

    def _track(self, page: Page) -> dict:
        """Start counting in-flight requests of a page (once). Only requests that can change the UI count:
        documents, scripts, XHR/fetch. Images, fonts, media, styles, websockets and event streams never block."""
        inflight = self._inflight.get(page)
        if inflight is not None:
            return inflight
        inflight = {}
        self._inflight[page] = inflight

        def started(req: Any) -> None:
            if req.resource_type in _QUIET_TYPES:
                inflight[req] = time.monotonic()

        def done(req: Any) -> None:
            inflight.pop(req, None)

        page.on("request", started)
        page.on("requestfinished", done)
        page.on("requestfailed", done)
        return inflight

    async def wait_settled(self, page: Page, settle_ms: int = 500) -> None:
        """Return as soon as the page is quiet instead of sleeping a fixed time.

        Quiet = no UI-relevant request in flight for 150 ms and no DOM mutation for 120 ms. Requests running longer
        than 2 s (long-poll, streaming, slow analytics) are ignored so they cannot hold every action hostage — the
        old networkidle wait hit its full timeout on any page with polling. Upper bound: 3 x settle_ms
        (min 0.8 s, max 3 s)."""
        inflight = self._track(page)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=4000)
        except Exception:
            pass
        start = time.monotonic()
        cap = min(3.0, max(0.8, settle_ms * 3 / 1000))
        net_quiet_since: Optional[float] = None
        while True:
            now = time.monotonic()
            if now - start >= cap:
                return
            busy = [t for t in inflight.values() if now - t < 2.0]
            if busy:
                net_quiet_since = None
            else:
                net_quiet_since = net_quiet_since or now
                if now - net_quiet_since >= 0.15 and now - start >= 0.06:
                    try:
                        idle_ms = await page.evaluate(
                            "() => performance.now() - (window.__mcLastMutation || 0)")
                    except Exception:
                        idle_ms = 0  # navigation in progress: not settled yet
                    if idle_ms >= 120:
                        return
            try:
                await asyncio.sleep(0.04)
            except Exception:
                return

    async def extract_dom_state(self, page: Page) -> dict[str, Any]:
        """Resiliently extract DOM state, retrying cleanly if a navigation destroys the JS context."""
        last_err: Optional[Exception] = None
        for attempt in range(4):
            try:
                cur_url = page.url or ""
                if cur_url.startswith(("chrome-error://", "about:blank")):
                    return {
                        "url": cur_url,
                        "route_epoch": 0,
                        "page_title_label": "",
                        "has_modal": False,
                        "elements": [],
                    }
                installed = await page.evaluate("() => !!window.__MYTHCRAWL__")
                if not installed:
                    await page.evaluate(self._sensor_script)
                return await page.evaluate("() => window.__MYTHCRAWL__.extractState()")
            except Exception as exc:
                last_err = exc
                msg = str(exc).lower()
                transient = any(
                    hint in msg
                    for hint in (
                        "execution context was destroyed",
                        "cannot find context",
                        "frame was detached",
                        "most likely because of a navigation",
                    )
                )
                if not transient or attempt == 3:
                    break
                await self.wait_settled(page, settle_ms=400)

        self.logger.log(
            "extract_dom_failed",
            level="warning",
            url=page.url if not page.is_closed() else "",
            error=str(last_err) if last_err else "unknown",
        )
        return {
            "url": page.url if not page.is_closed() else self.config.target_url,
            "route_epoch": 0,
            "page_title_label": "",
            "has_modal": False,
            "elements": [],
        }

    async def click_element(self, page: Page, el: ElementInfo, role_label: str = "") -> bool:
        """Click an element while enforcing Layer-1 logout protection (Phase A1)."""
        if is_logout_element(el):
            self.logger.log(
                "logout_blocked_layer1",
                role=role_label,
                label=el.label,
                selector=el.css_selector,
            )
            return False

        # Prefer Shadow-DOM-aware click when inside a Shadow Root, else Playwright locator click
        if len(el.shadow_selectors) > 1:
            return bool(
                await page.evaluate(
                    "([chain, css]) => window.__MYTHCRAWL__.clickByChain(chain, css)",
                    [el.shadow_selectors, el.css_selector],
                )
            )
        try:
            loc = page.locator(el.css_selector).first
            if await loc.is_visible(timeout=1500):
                await loc.scroll_into_view_if_needed(timeout=1500)
                await loc.click(timeout=3000)
                return True
        except Exception:
            pass

        # Fallback to JS clickByChain
        try:
            return bool(
                await page.evaluate(
                    "([chain, css]) => window.__MYTHCRAWL__.clickByChain(chain, css)",
                    [el.shadow_selectors, el.css_selector],
                )
            )
        except Exception:
            return False

    async def capture_spotlight_screenshot(
        self,
        page: Page,
        el: ElementInfo,
        out_path: Path,
        caption: str = "",
    ) -> str:
        if not self.config.capture_screenshots:
            return ""
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            await page.evaluate(
                "([chain, css, cap]) => window.__MYTHCRAWL__.highlightElement(chain, css, cap)",
                [el.shadow_selectors, el.css_selector, caption[:40]],
            )
            await page.screenshot(path=str(out_path), full_page=False)
            await page.evaluate("() => window.__MYTHCRAWL__.clearHighlight()")
            return str(out_path)
        except Exception:
            try:
                await page.evaluate("() => window.__MYTHCRAWL__.clearHighlight()")
            except Exception:
                pass
            return ""


# Resource types whose loading can still change the UI (wait_settled waits for these)
_QUIET_TYPES = {"document", "script", "xhr", "fetch"}

# Timestamp of the last DOM mutation, read by wait_settled
_MUTATION_CLOCK_JS = """
(() => {
  if (window.__mcMutationClock) return;
  window.__mcMutationClock = true;
  window.__mcLastMutation = performance.now();
  const start = () => {
    const root = document.documentElement;
    if (!root) return setTimeout(start, 10);
    new MutationObserver(() => { window.__mcLastMutation = performance.now(); })
      .observe(root, {subtree: true, childList: true, attributes: true, characterData: true});
  };
  start();
})();
"""
