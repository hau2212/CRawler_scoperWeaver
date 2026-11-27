"""Optional Thin AI Gateway sitting beside Central ScopeWeaver on the shared server.

Zero changes required to ScopeWeaver's Go codebase:
- Authenticates CLI runners with team API keys (`GATEWAY_API_KEYS`).
- Routes Fast-Lane LLM queries (`classify_element`, `generate_form_data`, `name_icon_element`,
  `is_same_state`) through a shared team cache and OpenAI-compatible provider (GLM/OpenAI/Ollama).
- Forwards finished crawl reports (`/api/v1/runs/sync`) to ScopeWeaver's Control API.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI(title="MythCrawl Thin AI Gateway (for Central ScopeWeaver)", version="0.1.0")

ALLOWED_KEYS = {k.strip() for k in os.getenv("GATEWAY_API_KEYS", "dev-local-key").split(",") if k.strip()}
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
SCOPEWEAVER_URL = os.getenv("SCOPEWEAVER_URL", "http://scopeweaver:8080").rstrip("/")
SCOPEWEAVER_TOKEN = os.getenv("SCOPEWEAVER_TOKEN", "")
CACHE_FILE = Path(os.getenv("GATEWAY_CACHE_FILE", "/data/shared_llm_cache.json"))


def _load_shared_cache() -> Dict[str, Any]:
    if CACHE_FILE.exists():
        try:
            return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_shared_cache(cache: Dict[str, Any]) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


SHARED_CACHE: Dict[str, Any] = _load_shared_cache()


def verify_api_key(authorization: Optional[str] = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer API key")
    token = authorization.removeprefix("Bearer ").strip()
    if token not in ALLOWED_KEYS:
        raise HTTPException(status_code=403, detail="Invalid API key")
    return token


async def _query_llm_json(system_prompt: str, user_payload: Dict[str, Any], cache_tag: str) -> Dict[str, Any]:
    cache_key = hashlib.sha256(
        (cache_tag + "::" + json.dumps(user_payload, sort_keys=True, ensure_ascii=False)).encode("utf-8")
    ).hexdigest()[:24]
    if cache_key in SHARED_CACHE:
        return {"result": SHARED_CACHE[cache_key], "tokens_used": 0, "cache_hit": True}

    if not LLM_API_KEY:
        raise HTTPException(status_code=503, detail="LLM_API_KEY not configured on gateway")

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{LLM_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {LLM_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": LLM_MODEL,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
            },
        )
        resp.raise_for_status()
        body = resp.json()

    content = body["choices"][0]["message"]["content"]
    parsed = json.loads(content)
    tokens = int(body.get("usage", {}).get("total_tokens", 0))
    SHARED_CACHE[cache_key] = parsed
    _save_shared_cache(SHARED_CACHE)
    return {"result": parsed, "tokens_used": tokens, "cache_hit": False}


@app.get("/health")
async def health() -> Dict[str, Any]:
    return {"status": "ok", "shared_cache_entries": len(SHARED_CACHE), "scopeweaver_url": SCOPEWEAVER_URL}


@app.post("/api/v1/fast/classify_element")
async def fast_classify(payload: Dict[str, Any], _: str = Depends(verify_api_key)) -> Dict[str, Any]:
    sys_prompt = (
        'Classify whether clicking this UI element performs a destructive/sensitive action '
        '(delete, payment, logout, password reset, account deactivation). '
        'Return strict JSON: {"danger": "safe" | "dangerous"}. When unsure, return "dangerous".'
    )
    return await _query_llm_json(sys_prompt, payload, "classify_element")


@app.post("/api/v1/fast/generate_form_data")
async def fast_form_data(payload: Dict[str, Any], _: str = Depends(verify_api_key)) -> Dict[str, Any]:
    sys_prompt = (
        "Generate realistic, benign sample values for every HTML form field so client-side validation passes. "
        "Do NOT include attack payloads. Return strict JSON: {\"values\": {\"<field_name>\": \"<value>\"}}."
    )
    return await _query_llm_json(sys_prompt, payload, "generate_form_data")


@app.post("/api/v1/fast/name_icon_element")
async def fast_name_icon(payload: Dict[str, Any], _: str = Depends(verify_api_key)) -> Dict[str, Any]:
    sys_prompt = (
        "Infer a short, human-readable Vietnamese UI button label (2-4 words, e.g. 'Sửa (icon)', 'Tải xuống (icon)') "
        "from its CSS selector and surrounding region context. Return strict JSON: {\"label\": \"...\"}."
    )
    return await _query_llm_json(sys_prompt, payload, "name_icon_element")


@app.post("/api/v1/fast/is_same_state")
async def fast_same_state(payload: Dict[str, Any], _: str = Depends(verify_api_key)) -> Dict[str, Any]:
    sys_prompt = (
        "Determine if two UI states sharing the same normalized URL represent the same structural page template "
        "(e.g., item detail #1 vs #2). When unsure, return false. Return strict JSON: {\"same\": true | false}."
    )
    return await _query_llm_json(sys_prompt, payload, "is_same_state")


class SyncPayload(BaseModel):
    project_name: str
    report: Dict[str, Any]


@app.post("/api/v1/runs/sync")
async def sync_to_scopeweaver(body: SyncPayload, _: str = Depends(verify_api_key)) -> Dict[str, Any]:
    """Forward crawl catalog & AuthZ candidates to ScopeWeaver's Control API."""
    run_id = hashlib.sha256(
        (body.project_name + str(body.report.get("generated_at", ""))).encode("utf-8")
    ).hexdigest()[:12]
    saved_path = CACHE_FILE.parent / f"run_{body.project_name}_{run_id}.json"
    saved_path.parent.mkdir(parents=True, exist_ok=True)
    saved_path.write_text(json.dumps(body.model_dump(), indent=2, ensure_ascii=False), encoding="utf-8")

    # Best-effort handoff to ScopeWeaver Control API if reachable
    forwarded = False
    try:
        headers = {"Content-Type": "application/json"}
        if SCOPEWEAVER_TOKEN:
            headers["Authorization"] = f"Bearer {SCOPEWEAVER_TOKEN}"
        async with httpx.AsyncClient(timeout=8.0, verify=False) as client:
            r = await client.post(
                f"{SCOPEWEAVER_URL}/api/tasks",
                headers=headers,
                json={
                    "title": f"MythCrawl AuthZ Audit — {body.project_name}",
                    "target_url": body.report.get("target_url", ""),
                    "bfla_candidates": body.report.get("bfla_candidates", []),
                    "bola_candidates": body.report.get("bola_candidates", []),
                },
            )
            forwarded = r.status_code < 400
    except Exception:
        forwarded = False

    return {
        "status": "synced" if forwarded else "stored_on_gateway",
        "run_id": run_id,
        "dashboard_url": f"{SCOPEWEAVER_URL}/runs/{run_id}",
    }
