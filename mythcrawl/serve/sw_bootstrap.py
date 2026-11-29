"""Configure a running ScopeWeaver for the bundle (idempotent: safe to run on every `docker compose up`).

Uses ScopeWeaver's own HTTP API (verified against cskwork/scopeweaver source):
  POST /api/auth/init | /api/auth/login (user "ARTEX")      → JWT (Authorization: Bearer)
  GET/POST /api/mcp, POST /api/mcp/{id}/refresh             → register MythCrawl + Burp MCP (transport "http",
                                                              headers in the `env` map)
  GET/POST/PUT /api/intercept/rules                         → approval + deny rules (PreToolUse on tool calls)
  PUT /api/settings {"global_proxy": ...}                   → ScopeWeaver's own MITM (8788) upstream → Burp
Tool names inside ScopeWeaver are mcp__<server>__<tool>.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

# pentest = standalone chat agent (simplest way to run a crawl); worker = executes task intents;
# auto = default chat agent people often start with
AGENTS_TO_GRANT = ["pentest", "worker", "auto"]

RULES = [
    {
        "name": "MythCrawl · duyệt request ghi",
        "match_target": "tool_name", "match_type": "string", "pattern": "send_held_request", "action": "ask",
        "message": "Agent muốn GỬI THẬT một request ghi dữ liệu (POST/PUT/PATCH/DELETE). Xem held_id, URL, lý do rồi "
                   "duyệt hoặc từ chối.",
        "priority": 100, "enabled": True, "timeout_enabled": True, "timeout_seconds": 900, "timeout_action": "deny",
    },
    {
        "name": "Burp MCP · chặn gửi request / đổi cấu hình Burp",
        "match_target": "tool_name", "match_type": "regex",
        "pattern": r"^mcp__burp__(send_http1_request|send_http2_request|send_to_intruder|set_proxy_intercept_state|"
                   r"set_task_execution_engine_state|set_project_options|set_user_options|set_active_editor_contents)$",
        "action": "deny",
        "message": "Không gửi traffic tới target bằng Burp MCP (bỏ qua cổng gắn tag của role). Dùng "
                   "mcp__mythcrawl__http_request; Burp MCP chỉ để đọc lịch sử / tạo tab Repeater.",
        "priority": 100, "enabled": True, "timeout_enabled": False, "timeout_seconds": 0, "timeout_action": "deny",
    },
]


# Command / code forms only (not plain English words like "requests"), so a Skill call's free-text args never match
HTTP_CLIENT_WORDS = (r"\bcurl\b|\bwget\b|\bhttpie\b|\bncat\b|\bnmap\b|\bffuf\b|\bgobuster\b|playwright-cli|"
                     r"requests\.(get|post|put|patch|delete|head|request|session)\b|httpx\.|aiohttp|urllib\.request|"
                     r"axios[.(]|fetch\(")


def bypass_rule(hosts: List[str]) -> Optional[Dict[str, Any]]:
    """Deny shell/script HTTP clients that target the crawl target directly (they bypass the role ports → no tags).

    Matches on tool_input, so it only fires when an HTTP client word AND a target host appear in the same call;
    MythCrawl's own MCP tools (JSON args, no client words) are unaffected.
    """
    import re

    clean = sorted({h.split("://")[-1].split("/")[0].lower() for h in hosts if h})
    if not clean:
        return None
    alt = "|".join(re.escape(h) for h in clean)
    return {
        "name": "MythCrawl · chặn Bash/curl tới target (bỏ qua cổng role)",
        "match_target": "tool_input", "match_type": "regex",
        "pattern": rf"(?i)({HTTP_CLIENT_WORDS})[^\n]{{0,600}}({alt})",
        "action": "deny",
        "message": "Không gửi request tới target bằng Bash/script: request sẽ không có tag role. Dùng skill "
                   "crawl-api-roles với tool mcp__mythcrawl__* (http_request / navigate / click ...).",
        "priority": 110, "enabled": True, "timeout_enabled": False, "timeout_seconds": 0, "timeout_action": "deny",
    }


@dataclass
class BootstrapResult:
    steps: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    ok: bool = True


class ScopeWeaverAdmin:
    def __init__(self, base_url: str, password: str, timeout: float = 60.0) -> None:
        self.base = base_url.rstrip("/")
        self.password = password
        self.http = httpx.Client(timeout=timeout)
        self.token = ""

    def wait_ready(self, seconds: float = 240) -> None:
        deadline = time.monotonic() + seconds
        last = ""
        while time.monotonic() < deadline:
            try:
                r = self.http.get(f"{self.base}/api/auth/status")
                if r.status_code == 200:
                    return
                last = f"HTTP {r.status_code}"
            except httpx.HTTPError as exc:
                last = type(exc).__name__
            time.sleep(2)
        raise RuntimeError(f"ScopeWeaver không sẵn sàng tại {self.base} ({last})")

    def login(self) -> str:
        initialized = self.http.get(f"{self.base}/api/auth/status").json().get("initialized")
        if not initialized:
            r = self.http.post(f"{self.base}/api/auth/init", json={"password": self.password})
            action = "đặt mật khẩu admin lần đầu"
        else:
            r = self.http.post(f"{self.base}/api/auth/login", json={"username": "ARTEX", "password": self.password})
            action = "đăng nhập admin"
        if r.status_code != 200:
            raise RuntimeError(f"ScopeWeaver: không {action} được (HTTP {r.status_code}: {r.text[:200]})")
        self.token = r.json()["token"]
        self.http.headers["Authorization"] = f"Bearer {self.token}"
        return action

    # -------------------------------------------------------------- MCP servers

    def upsert_mcp(self, name: str, url: str, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        servers = self.http.get(f"{self.base}/api/mcp").json().get("servers") or []
        existing = next((s for s in servers if s.get("name") == name), None)
        body = {"name": name, "transport": "http", "url": url, "env": headers or {}, "args": [], "enabled": True,
                "insecure": False}
        if existing:
            body["id"] = existing["id"]
        r = self.http.post(f"{self.base}/api/mcp", json=body)
        r.raise_for_status()
        mid = r.json()["id"]
        if existing:
            self.http.post(f"{self.base}/api/mcp/{mid}/refresh")
        tools = self.mcp_tools(mid)
        return {"id": mid, "created": not existing, "tools": tools}

    def mcp_tools(self, mid: int) -> List[str]:
        r = self.http.get(f"{self.base}/api/mcp/{mid}/tools")
        if r.status_code != 200:
            return []
        data = r.json()
        items = data.get("tools", data) if isinstance(data, dict) else data
        names = []
        for t in items or []:
            names.append(t.get("name") if isinstance(t, dict) else str(t))
        return [n for n in names if n]

    # -------------------------------------------------------------- interception rules

    def upsert_rule(self, rule: Dict[str, Any]) -> str:
        rules = self.http.get(f"{self.base}/api/intercept/rules").json().get("rules") or []
        existing = next((x for x in rules if x.get("name") == rule["name"]), None)
        if existing:
            r = self.http.put(f"{self.base}/api/intercept/rules/{existing['id']}", json=rule)
            verb = "cập nhật"
        else:
            r = self.http.post(f"{self.base}/api/intercept/rules", json=rule)
            verb = "tạo"
        if r.status_code != 200:
            raise RuntimeError(f"Rule '{rule['name']}': HTTP {r.status_code} {r.text[:200]}")
        return verb

    def set_global_proxy(self, proxy: str) -> None:
        r = self.http.put(f"{self.base}/api/settings", json={"global_proxy": proxy})
        if r.status_code != 200:
            raise RuntimeError(f"global_proxy: HTTP {r.status_code} {r.text[:200]}")

    def upsert_skill(self, name: str, skill_md: str) -> str:
        """Create the skill through the API (so it works without bind mounts), or overwrite its SKILL.md."""
        front, _, body = skill_md.partition("\n---\n")
        meta = {}
        for line in front.splitlines():
            if ":" in line and not line.startswith("---"):
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        r = self.http.post(f"{self.base}/api/skills", json={
            "name": name, "description": meta.get("description", name),
            "mcps": [m.strip() for m in meta.get("mcps", "").split(",") if m.strip()], "instructions": body})
        if r.status_code in (200, 201):
            created = "tạo mới"
        elif r.status_code == 409:
            created = "cập nhật"
        else:
            raise RuntimeError(f"Skill {name}: HTTP {r.status_code} {r.text[:200]}")
        w = self.http.put(f"{self.base}/api/skills/{name}/files/SKILL.md", json={"content": skill_md})
        if w.status_code != 200:
            raise RuntimeError(f"Skill {name}: ghi SKILL.md lỗi HTTP {w.status_code} {w.text[:200]}")
        return created

    def grant_visibility(self, agent_key: str, mcp_ids: List[int], skill: str) -> Optional[str]:
        """Make the skill (and MCP servers) visible to one agent, merged with what it already sees.

        ScopeWeaver agents only get skills/MCP listed in their agent_visibility; PUT replaces the whole set.
        """
        r = self.http.get(f"{self.base}/api/agents/{agent_key}/visibility")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        cur = r.json()
        mcp = sorted({int(x) for x in (cur.get("mcp") or [])} | set(mcp_ids))
        skills = sorted(set(cur.get("skill") or []) | {skill})
        w = self.http.put(f"{self.base}/api/agents/{agent_key}/visibility", json={"mcp": mcp, "skill": skills})
        if w.status_code != 200:
            raise RuntimeError(f"Agent {agent_key}: HTTP {w.status_code} {w.text[:200]}")
        return agent_key

    def skills(self) -> List[str]:
        r = self.http.get(f"{self.base}/api/skills")
        if r.status_code != 200:
            return []
        data = r.json()
        items = data.get("skills", data) if isinstance(data, dict) else data
        return [s.get("name") if isinstance(s, dict) else str(s) for s in items or []]


def bootstrap(
    scopeweaver_url: str,
    admin_password: str,
    mythcrawl_mcp_url: str,
    mythcrawl_token: str,
    burp_mcp_url: Optional[str] = None,
    global_proxy: Optional[str] = None,
    wait_seconds: float = 240,
    target_hosts: Optional[List[str]] = None,
) -> BootstrapResult:
    res = BootstrapResult()
    sw = ScopeWeaverAdmin(scopeweaver_url, admin_password)
    sw.wait_ready(wait_seconds)
    res.steps.append(f"ScopeWeaver: {sw.login()}")

    mc = sw.upsert_mcp("mythcrawl", mythcrawl_mcp_url,
                       {"Authorization": f"Bearer {mythcrawl_token}"} if mythcrawl_token else {})
    res.steps.append(f"MCP mythcrawl ({'tạo mới' if mc['created'] else 'cập nhật'}): {len(mc['tools'])} tool")
    if not mc["tools"]:
        res.ok = False
        res.warnings.append("ScopeWeaver chưa thấy tool nào của MythCrawl — kiểm tra container mythcrawl + token.")

    if burp_mcp_url:
        bm = sw.upsert_mcp("burp", burp_mcp_url)
        res.steps.append(f"MCP burp ({'tạo mới' if bm['created'] else 'cập nhật'}): {len(bm['tools'])} tool")
        if not bm["tools"]:
            res.warnings.append("Chưa đọc được tool của Burp MCP — bật Burp + extension MCP rồi bấm Refresh ở "
                                "System → MCP (hoặc chạy lại bootstrap).")

    rules = list(RULES)
    extra = bypass_rule(target_hosts or [])
    if extra:
        rules.append(extra)
    else:
        res.warnings.append("Không đọc được target từ config → chưa tạo rule chặn Bash/curl tới target.")
    for rule in rules:
        res.steps.append(f"Interception rule '{rule['name']}': {sw.upsert_rule(rule)}")

    if global_proxy is not None:
        sw.set_global_proxy(global_proxy)
        res.steps.append(f"global_proxy (traffic MITM 8788 của ScopeWeaver) → {global_proxy or 'đi thẳng'}")

    from pathlib import Path

    skill_md = (Path(__file__).parent / "skills" / "crawl-api-roles" / "SKILL.md").read_text(encoding="utf-8")
    res.steps.append(f"Skill crawl-api-roles: {sw.upsert_skill('crawl-api-roles', skill_md)}")
    if "crawl-api-roles" not in sw.skills():
        res.warnings.append("ScopeWeaver chưa liệt kê skill crawl-api-roles.")

    # Agents only see skills/MCP made visible to them: chat agent "pentest" and task workers
    mcp_ids = [mc["id"]] + ([bm["id"]] if burp_mcp_url else [])
    granted = [k for k in AGENTS_TO_GRANT if sw.grant_visibility(k, mcp_ids, "crawl-api-roles")]
    res.steps.append(f"Bật skill + MCP cho agent: {', '.join(granted) or '(không tìm thấy agent)'}")
    return res
