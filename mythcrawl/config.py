"""Pydantic configuration models and YAML loader (Phase A0)."""

from __future__ import annotations

import os
import re
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator


class WriteMode(str, Enum):
    CAPTURE_ONLY = "capture_only"
    READ_ONLY = "read_only"
    ACTIVE = "active"


class ViewportConfig(BaseModel):
    width: int = Field(default=1280, ge=800, le=3840)
    height: int = Field(default=800, ge=600, le=2160)


class LoginConfig(BaseModel):
    login_url: Optional[str] = None
    username_selector: str = "input[type='email'], input[name='username'], input[name='email']"
    password_selector: str = "input[type='password'], input[name='password']"
    submit_selector: str = "button[type='submit'], input[type='submit']"
    username: Optional[str] = None
    password: Optional[str] = None
    success_marker_selector: Optional[str] = None
    success_cookie_name: Optional[str] = None
    success_storage_key: Optional[str] = None
    success_url_not_contains: Optional[str] = "login"
    extra_headers: Dict[str, str] = Field(default_factory=dict)
    pre_click_selectors: List[str] = Field(default_factory=list)
    # How long to wait after clicking submit for the logged-in marker (slow portals / proxy chains)
    wait_after_submit_ms: int = Field(default=12000, ge=1000, le=120000)


class RoleConfig(BaseModel):
    label: str = Field(..., min_length=1)
    privilege_rank: int = Field(..., ge=0, description="0 = highest privilege (R0 master)")
    account_ref: str = Field(default="")
    budget_multiplier: float = Field(default=1.0, ge=0.2, le=5.0)
    login: Optional[LoginConfig] = None
    storage_state_path: Optional[str] = None
    start_urls: List[str] = Field(default_factory=list)
    cookies: List[Dict[str, str]] = Field(default_factory=list)
    extra_headers: Dict[str, str] = Field(default_factory=dict)
    # Per-role tag headers (merged on top of the auto-generated role/account tags; always overwrite)
    tag_headers: Dict[str, str] = Field(default_factory=dict)
    # Per-role upstream proxy (e.g. one Burp listener port per account); falls back to CrawlerConfig.upstream_proxy
    proxy: Optional[str] = None
    # Skip-login session material (SSO / MFA / captcha): injected by the crawler, never typed by the AI.
    #   extra_headers  -> e.g. {"Authorization": "Bearer eyJ..."}; stamped on in-scope requests only
    #   cookies        -> e.g. [{"name": "SESSION", "value": "..."}]
    #   local_storage / session_storage -> e.g. {"access_token": "eyJ..."} for SPAs that read the token from storage
    local_storage: Dict[str, str] = Field(default_factory=dict)
    session_storage: Dict[str, str] = Field(default_factory=dict)
    # Optional URL (absolute or path) that must answer 2xx with this session, e.g. "/api/auth/me"
    session_check_url: Optional[str] = None
    # True = the user logs in by hand in a real browser (`mythcrawl login`), the crawler reuses storage_state_path
    manual_login: bool = False

    def auth_method(self) -> str:
        """login (script fills username/password) | session (headers/cookies/storage) | manual (saved browser
        state from `mythcrawl login`) | none"""
        if self.login is not None:
            return "login"
        if self.extra_headers or self.cookies or self.local_storage or self.session_storage:
            return "session"
        if self.manual_login:
            return "manual"
        return "none"

    @field_validator("label")
    @classmethod
    def normalize_label(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Role label cannot be empty")
        return cleaned


class BudgetConfig(BaseModel):
    max_time_seconds: int = Field(default=300, ge=10, le=86400)
    max_states: int = Field(default=80, ge=1, le=5000)
    max_actions: int = Field(default=250, ge=1, le=20000)
    max_depth: int = Field(default=5, ge=1, le=25)
    max_pagination_pages: int = Field(default=3, ge=1, le=20)
    max_table_rows: int = Field(default=2, ge=1, le=20)
    max_scroll_steps: int = Field(default=4, ge=0, le=30)
    baseline_polling_seconds: float = Field(default=2.0, ge=0.0, le=15.0)
    action_settle_ms: int = Field(default=500, ge=100, le=10000)
    max_body_bytes: int = Field(default=16384, ge=512, le=262144)


class TaggingConfig(BaseModel):
    """Infrastructure-level request tagging: the crawler (never the AI) stamps every in-scope request."""

    enabled: bool = True
    role_header: str = "X-Role-Tag"
    account_header: str = "X-Account-Tag"
    # Static headers of the team's current process, added to every in-scope request of every role
    static_headers: Dict[str, str] = Field(default_factory=dict)


class CoverageConfig(BaseModel):
    """Coverage loop: crawl -> compare with the static API/route map -> seed new tasks -> repeat."""

    enabled: bool = True
    max_rounds: int = Field(default=4, ge=1, le=20)
    # Stop after this many consecutive rounds that found no new endpoint
    stable_rounds: int = Field(default=1, ge=1, le=5)
    # Use routes found in JS bundles (router config, hash links) as extra entry URLs
    seed_routes_from_js: bool = True
    # Directly call GET endpoints that only appear in the JS/OpenAPI map (no {id}, not destructive).
    # Requests still pass the route guard, so they are tagged, scoped and visible in Burp.
    probe_ghost_get: bool = False
    max_ghost_probes: int = Field(default=40, ge=0, le=1000)


class WeaverConfig(BaseModel):
    enabled: bool = False
    server_url: str = "http://127.0.0.1:8088"
    api_key: str = ""
    project_name: str = "default-audit"
    timeout_seconds: float = Field(default=8.0, ge=1.0, le=60.0)
    max_llm_calls: int = Field(default=60, ge=0, le=5000)
    max_tokens: int = Field(default=80000, ge=0, le=5000000)
    circuit_breaker_threshold: int = Field(default=3, ge=1, le=20)
    cache_path: str = "./output/llm_cache.json"
    sync_on_finish: bool = False
    # "after": algorithm crawls first with NO LLM, then Weaver revisits only the flagged spots (default)
    # "inline": LLM slots are consulted during the crawl itself (legacy behaviour)
    phase: str = Field(default="after", pattern="^(after|inline)$")
    phase_time_seconds: int = Field(default=120, ge=10, le=3600)
    phase_max_actions: int = Field(default=60, ge=1, le=2000)


class CrawlerConfig(BaseModel):
    target_url: str
    scope_hosts: List[str] = Field(default_factory=list)
    roles: List[RoleConfig] = Field(..., min_length=1)
    write_mode: WriteMode = WriteMode.CAPTURE_ONLY
    output_dir: str = "./output"
    headless: bool = True
    browser_channel: str = "auto"
    viewport: ViewportConfig = Field(default_factory=ViewportConfig)
    capture_screenshots: bool = False
    enable_static_js_scan: bool = True
    search_keywords: List[str] = Field(default_factory=lambda: ["test", "admin"])
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    weaver: WeaverConfig = Field(default_factory=WeaverConfig)
    tagging: TaggingConfig = Field(default_factory=TaggingConfig)
    coverage: CoverageConfig = Field(default_factory=CoverageConfig)
    # Upstream proxy for every role (typically Burp: http://127.0.0.1:8080)
    upstream_proxy: Optional[str] = None

    @field_validator("target_url")
    @classmethod
    def validate_target_url(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Invalid target_url '{value}': must include http:// or https:// and host")
        return value.strip()

    @model_validator(mode="after")
    def finalize_scope_and_roles(self) -> "CrawlerConfig":
        # Derive default scope host (plus www. twin) from target_url if omitted
        target_parsed = urlparse(self.target_url)
        target_netloc = target_parsed.netloc.lower()
        user_provided_scope = bool(self.scope_hosts)
        normalized_hosts: List[str] = []
        for host in self.scope_hosts:
            cleaned = host.strip().lower()
            if cleaned.startswith("http://") or cleaned.startswith("https://"):
                cleaned = urlparse(cleaned).netloc.lower()
            if cleaned and cleaned not in normalized_hosts:
                normalized_hosts.append(cleaned)
        if target_netloc and target_netloc not in normalized_hosts:
            normalized_hosts.insert(0, target_netloc)
        if not user_provided_scope and target_netloc:
            if target_netloc.startswith("www."):
                bare = target_netloc[4:]
                if bare and bare not in normalized_hosts:
                    normalized_hosts.append(bare)
            elif not target_netloc.startswith(("127.", "localhost")):
                www_twin = "www." + target_netloc
                if www_twin not in normalized_hosts:
                    normalized_hosts.append(www_twin)
        self.scope_hosts = normalized_hosts

        # Ensure unique role labels and deterministic privilege_rank sorting (0 = highest)
        seen_labels = set()
        for role in self.roles:
            low = role.label.lower()
            if low in seen_labels:
                raise ValueError(f"Duplicate role label '{role.label}'")
            seen_labels.add(low)
            if not role.account_ref and role.login and role.login.username:
                role.account_ref = role.login.username
            if not role.storage_state_path:
                safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in role.label.lower())
                role.storage_state_path = str(Path(self.output_dir) / "sessions" / f"{safe}_state.json")

        self.roles = sorted(self.roles, key=lambda r: (r.privilege_rank, r.label.lower()))
        return self

    def ordered_roles(self) -> List[RoleConfig]:
        return sorted(self.roles, key=lambda r: (r.privilege_rank, r.label.lower()))

    def proxy_for_role(self, role: RoleConfig) -> Optional[str]:
        return role.proxy or self.upstream_proxy

    def tag_headers_for_role(self, role: RoleConfig) -> Dict[str, str]:
        """Exact header values that must be present on every in-scope request of this role."""
        if not self.tagging.enabled:
            return {}
        tags: Dict[str, str] = {}
        tags.update(self.tagging.static_headers)
        if self.tagging.role_header:
            tags[self.tagging.role_header] = role.label
        if self.tagging.account_header:
            tags[self.tagging.account_header] = role.account_ref or role.label
        tags.update(role.tag_headers)
        return {k: str(v) for k, v in tags.items() if k}

    def is_host_in_scope(self, url: str) -> bool:
        try:
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https", "ws", "wss"):
                return False
            netloc = parsed.netloc.lower()
            hostname = (parsed.hostname or "").lower()
            for allowed in self.scope_hosts:
                if netloc == allowed or hostname == allowed:
                    return True
                if allowed.startswith("*.") and hostname.endswith(allowed[1:]):
                    return True
            return False
        except Exception:
            return False


ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def expand_env_refs(value: Any, missing: Optional[List[str]] = None) -> Any:
    """Replace `${VAR}` inside every string with the environment value (secrets stay out of the YAML file)."""
    if isinstance(value, dict):
        return {k: expand_env_refs(v, missing) for k, v in value.items()}
    if isinstance(value, list):
        return [expand_env_refs(v, missing) for v in value]
    if isinstance(value, str):
        def _sub(m: "re.Match[str]") -> str:
            name = m.group(1)
            if name not in os.environ:
                if missing is not None:
                    missing.append(name)
                return m.group(0)
            return os.environ[name]
        return ENV_REF_RE.sub(_sub, value)
    return value


def load_config(path: str | Path, expand_env: bool = True) -> CrawlerConfig:
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Config file must contain a YAML mapping: {config_path}")
    if expand_env:
        missing: List[str] = []
        raw = expand_env_refs(raw, missing)
        if missing:
            names = ", ".join(sorted(set(missing)))
            raise ValueError(f"Thiếu biến môi trường: {names} (được tham chiếu dạng ${{VAR}} trong {config_path})")
    return CrawlerConfig.model_validate(raw)
