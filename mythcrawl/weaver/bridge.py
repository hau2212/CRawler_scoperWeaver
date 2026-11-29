"""ScopeWeaver + Thin AI Gateway Bridge (Phase B0) with disk cache, schema validation, circuit breaker & --no-llm fallback."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import yaml
from pydantic import BaseModel, Field, ValidationError

from mythcrawl.config import WeaverConfig
from mythcrawl.logging_utils import JsonlLogger
from mythcrawl.models import DangerDecision, ElementInfo, ReconciliationReport, State

CREDENTIALS_PATH = Path.home() / ".mythcrawl" / "credentials.yaml"


class ClassifyResult(BaseModel):
    danger: str = Field(..., pattern="^(safe|dangerous)$")


class FormDataResult(BaseModel):
    values: Dict[str, str] = Field(default_factory=dict)


class SameStateResult(BaseModel):
    same: bool


class IconNameResult(BaseModel):
    label: str = Field(..., min_length=1, max_length=48)


def save_saved_credentials(server_url: str, api_key: str) -> Path:
    CREDENTIALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    CREDENTIALS_PATH.write_text(
        yaml.safe_dump({"server_url": server_url.strip(), "api_key": api_key.strip()}, sort_keys=False),
        encoding="utf-8",
    )
    return CREDENTIALS_PATH


def load_saved_credentials() -> Dict[str, str]:
    if not CREDENTIALS_PATH.exists():
        return {}
    try:
        data = yaml.safe_load(CREDENTIALS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


class WeaverBridge:
    """Thin client talking to Central ScopeWeaver + AI Gateway with strict deterministic fallback.

    - Fast Lane (`/api/v1/fast/<fn>`): classify_element, generate_form_data, name_icon_element, is_same_state.
    - Sync Lane (`/api/v1/runs/sync`): pushes master_catalog, role_matrix, and AuthZ candidates to ScopeWeaver GUI.
    - Built-in disk cache, call/token budget guard, 1x retry, strict JSON validation, and N-error circuit breaker.
    """

    def __init__(self, config: WeaverConfig, logger: JsonlLogger, force_no_llm: bool = False) -> None:
        self.config = config
        self.logger = logger
        self.force_no_llm = force_no_llm

        saved = load_saved_credentials()
        self.server_url = (config.server_url or saved.get("server_url") or "").rstrip("/")
        self.api_key = config.api_key or saved.get("api_key") or ""

        self.cache_path = Path(config.cache_path)
        self._cache: Dict[str, Any] = self._load_cache()
        self.calls_made: int = 0
        self.cache_hits: int = 0
        self.tokens_used: int = 0
        self.consecutive_errors: int = 0
        self.circuit_open: bool = False
        # Paused during the algorithm phase when weaver.phase == "after"
        self.paused: bool = False
        self.reachable: Optional[bool] = None

    @property
    def can_assist(self) -> bool:
        """Could Weaver help if un-paused? (enabled, configured, reachable, within budget)."""
        if self.force_no_llm or not self.config.enabled or self.circuit_open or not self.server_url:
            return False
        if self.reachable is False:
            return False
        return self.calls_made < self.config.max_llm_calls and self.tokens_used < self.config.max_tokens

    def unavailable_reason(self) -> str:
        if self.force_no_llm:
            return "chạy với --no-llm"
        if not self.config.enabled:
            return "weaver.enabled = false"
        if not self.server_url:
            return "chưa cấu hình weaver.server_url"
        if self.reachable is False:
            return f"không kết nối được {self.server_url}"
        if self.circuit_open:
            return "gateway lỗi liên tiếp (circuit breaker)"
        return "hết ngân sách LLM"

    async def check_health(self) -> bool:
        """GET /health once; result cached in `reachable`."""
        if not self.server_url:
            self.reachable = False
            return False
        try:
            async with httpx.AsyncClient(timeout=min(5.0, self.config.timeout_seconds), verify=False) as client:
                resp = await client.get(f"{self.server_url}/health")
            self.reachable = resp.status_code < 500
        except httpx.HTTPError:
            self.reachable = False
        self.logger.log("weaver_health", server_url=self.server_url, reachable=self.reachable)
        return bool(self.reachable)

    @property
    def active(self) -> bool:
        if self.paused or self.reachable is False:
            return False
        if self.force_no_llm or not self.config.enabled or self.circuit_open:
            return False
        if not self.server_url:
            return False
        if self.calls_made >= self.config.max_llm_calls or self.tokens_used >= self.config.max_tokens:
            return False
        return True

    def _load_cache(self) -> Dict[str, Any]:
        if not self.cache_path.exists():
            return {}
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_cache(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self._cache, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _cache_key(self, fn_name: str, payload: Dict[str, Any]) -> str:
        raw = fn_name + "::" + json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    async def _call_fast_lane(
        self,
        fn_name: str,
        payload: Dict[str, Any],
        schema_cls: type[BaseModel],
    ) -> Optional[BaseModel]:
        key = self._cache_key(fn_name, payload)
        if key in self._cache:
            try:
                parsed = schema_cls.model_validate(self._cache[key])
                self.cache_hits += 1
                self.logger.llm_call(fn_name, cache_hit=True, latency_ms=0.0, success=True, fallback_used=False)
                return parsed
            except ValidationError:
                pass

        if not self.active:
            return None

        url = f"{self.server_url}/api/v1/fast/{fn_name}"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        t0 = time.monotonic()
        last_error = ""
        for attempt in range(2):  # 1 retry on failure (B0)
            try:
                async with httpx.AsyncClient(timeout=self.config.timeout_seconds, verify=False) as client:
                    resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                body = resp.json()
                result_data = body.get("result", body)
                tokens = int(body.get("tokens_used", 0)) if isinstance(body, dict) else 0
                validated = schema_cls.model_validate(result_data)

                self.calls_made += 1
                self.tokens_used += tokens
                self.consecutive_errors = 0
                self._cache[key] = validated.model_dump()
                self._save_cache()
                self.logger.llm_call(
                    fn_name,
                    cache_hit=False,
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                    success=True,
                    fallback_used=False,
                    tokens_used=tokens,
                )
                return validated
            except (httpx.HTTPError, ValueError, ValidationError) as exc:
                last_error = str(exc)

        self.consecutive_errors += 1
        if self.consecutive_errors >= self.config.circuit_breaker_threshold:
            self.circuit_open = True
            self.logger.log(
                "llm_circuit_breaker_opened",
                level="warning",
                consecutive_errors=self.consecutive_errors,
            )
        self.logger.llm_call(
            fn_name,
            cache_hit=False,
            latency_ms=(time.monotonic() - t0) * 1000.0,
            success=False,
            fallback_used=True,
            error=last_error,
        )
        return None

    async def classify_element(self, el: ElementInfo, page_title: str, page_url: str) -> DangerDecision:
        """Phase B1: classify ambiguous element; safe fallback = DANGEROUS."""
        if not self.active:
            return DangerDecision.DANGEROUS
        res = await self._call_fast_lane(
            "classify_element",
            {
                "signature": el.signature,
                "label": el.label,
                "aria_label": el.aria_label,
                "role": el.role,
                "title": el.title,
                "regions": el.ui_regions,
                "page_title": page_title,
                "page_url": page_url,
            },
            ClassifyResult,
        )
        if isinstance(res, ClassifyResult):
            return DangerDecision.SAFE if res.danger == "safe" else DangerDecision.DANGEROUS
        return DangerDecision.DANGEROUS

    async def generate_form_data(
        self,
        form_fields: List[Dict[str, Any]],
        page_title: str,
        submit_label: str,
    ) -> Dict[str, str]:
        """Phase B2: generate validation-passing values for a form; fallback = empty dict (deterministic fill)."""
        if not self.active or not form_fields:
            return {}
        compact_fields = [
            {
                "name": f.get("name"),
                "type": f.get("type"),
                "label": f.get("label"),
                "placeholder": f.get("placeholder"),
                "required": f.get("required"),
                "pattern": f.get("pattern"),
                "minlength": f.get("minlength"),
                "maxlength": f.get("maxlength"),
                "options": [o.get("value") for o in (f.get("options") or [])[:8]],
            }
            for f in form_fields
        ]
        res = await self._call_fast_lane(
            "generate_form_data",
            {"page_title": page_title, "submit_label": submit_label, "fields": compact_fields},
            FormDataResult,
        )
        return res.values if isinstance(res, FormDataResult) else {}

    async def name_icon_element(self, el: ElementInfo) -> str:
        """Phase B1b: give a readable human label to completely unlabelled icon-only buttons."""
        if not self.active:
            return ""
        res = await self._call_fast_lane(
            "name_icon_element",
            {
                "signature": el.signature,
                "css_selector": el.css_selector,
                "regions": el.ui_regions,
                "row_context": el.row_context,
                "page_title": el.page_title_label,
            },
            IconNameResult,
        )
        return res.label if isinstance(res, IconNameResult) else ""

    async def is_same_state(self, state_a: State, state_b: State) -> bool:
        """Phase B3: check if two states with same url_norm represent the same template; fallback = False."""
        if not self.active:
            return False
        res = await self._call_fast_lane(
            "is_same_state",
            {
                "url_norm": state_a.url_norm,
                "state_a_title": state_a.page_title_label,
                "state_a_sigs": state_a.element_signatures[:25],
                "state_b_title": state_b.page_title_label,
                "state_b_sigs": state_b.element_signatures[:25],
            },
            SameStateResult,
        )
        return res.same if isinstance(res, SameStateResult) else False

    async def sync_report(self, report: ReconciliationReport) -> Optional[str]:
        """Sync Lane: upload finished crawl report & BFLA/BOLA candidates to Central ScopeWeaver Gateway."""
        if not self.server_url or not self.config.sync_on_finish:
            return None
        url = f"{self.server_url}/api/v1/runs/sync"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "project_name": self.config.project_name,
            "report": report.model_dump(),
        }
        try:
            async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
                resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            dashboard_url = str(data.get("dashboard_url") or "")
            self.logger.log("weaver_sync_succeeded", dashboard_url=dashboard_url)
            return dashboard_url
        except Exception as exc:
            self.logger.log("weaver_sync_failed", level="warning", error=str(exc))
            return None
