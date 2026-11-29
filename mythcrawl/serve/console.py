"""Web config console for the Docker stack (`/ui` on the `mythcrawl serve` port).

Replaces hand-editing YAML: target, scope, roles (password / token / cookie / none), tags, write mode, budget.
- The form is stored in <workdir>/console/form.json; secrets (passwords, tokens, cookie values) in secrets.json
  (0600) and are NEVER sent back to the browser — an empty secret field means "keep the stored value".
- Saving validates through CrawlerConfig, hot-swaps the session config (no container restart) and refreshes the
  ScopeWeaver rule that blocks Bash/curl to the target.
- "Thử đăng nhập" runs a real start_session (role browser → role port → Burp → target), so what you see is what
  the agent will get.
On first start the console seeds itself from /config/config.yaml (with ${VAR} resolved from .env).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from mythcrawl.config import BudgetConfig, CrawlerConfig, LoginConfig, RoleConfig, load_config

PRESETS = {
    "nhanh": {"max_time_seconds": 180, "max_states": 40, "max_actions": 120, "max_depth": 4},
    "vua": {"max_time_seconds": 600, "max_states": 150, "max_actions": 500, "max_depth": 6},
    "ky": {"max_time_seconds": 1800, "max_states": 500, "max_actions": 2000, "max_depth": 8},
}
SELECTOR_FIELDS = ("username_selector", "password_selector", "submit_selector", "success_marker_selector")


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "_", text).upper()


def _secret_ref(label: str, kind: str, name: str = "") -> str:
    return "MCUI_" + "_".join(x for x in (_slug(label), kind, _slug(name)) if x)


class ConsoleError(ValueError):
    pass


# ---------------------------------------------------------------------------- config <-> form


def config_to_form(cfg: CrawlerConfig) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Real CrawlerConfig → (form without secrets, secrets by ref)."""
    secrets: Dict[str, str] = {}
    roles = []
    for r in cfg.ordered_roles():
        method = {"login": "password", "session": "token", "manual": "none", "none": "none"}[r.auth_method()]
        if method == "token" and not r.extra_headers and r.cookies:
            method = "cookie"
        role: Dict[str, Any] = {"label": r.label, "account_ref": r.account_ref, "auth": method,
                                "session_check_url": r.session_check_url or "", "tag_headers": dict(r.tag_headers),
                                "login_url": "", "username": "", "password": {"ref": "", "set": False},
                                "headers": [], "cookies": []}
        if r.login:
            role["login_url"] = r.login.login_url or ""
            role["username"] = r.login.username or ""
            ref = _secret_ref(r.label, "PASSWORD")
            if r.login.password:
                secrets[ref] = r.login.password
            role["password"] = {"ref": ref, "set": bool(r.login.password)}
            defaults = LoginConfig()
            for f in SELECTOR_FIELDS:
                val = getattr(r.login, f) or ""
                role[f] = "" if val == (getattr(defaults, f) or "") else val
        for k, v in r.extra_headers.items():
            ref = _secret_ref(r.label, "H", k)
            secrets[ref] = v
            role["headers"].append({"name": k, "ref": ref, "set": True})
        for c in r.cookies:
            ref = _secret_ref(r.label, "C", c["name"])
            secrets[ref] = c["value"]
            role["cookies"].append({"name": c["name"], "ref": ref, "set": True})
        roles.append(role)
    target_host = cfg.target_url.split("://", 1)[-1].split("/")[0].lower()
    form = {
        "target_url": cfg.target_url,
        "scope_hosts": [h for h in cfg.scope_hosts if h not in (target_host, "www." + target_host)],
        "write_mode": cfg.write_mode.value,
        "tagging": {"role_header": cfg.tagging.role_header, "account_header": cfg.tagging.account_header,
                    "static_headers": dict(cfg.tagging.static_headers)},
        "budget": {k: getattr(cfg.budget, k) for k in ("max_time_seconds", "max_states", "max_actions", "max_depth")},
        "coverage": {"max_rounds": cfg.coverage.max_rounds, "probe_ghost_get": cfg.coverage.probe_ghost_get},
        "roles": roles,
    }
    return form, secrets


def _kv(items: Any) -> Dict[str, str]:
    if isinstance(items, dict):
        return {str(k).strip(): str(v) for k, v in items.items() if str(k).strip()}
    return {str(i.get("name", "")).strip(): str(i.get("value", "")) for i in items or [] if str(i.get("name", "")).strip()}


def form_to_config(form: Dict[str, Any], incoming_secrets: Dict[str, str], stored: Dict[str, str],
                   base: Optional[CrawlerConfig] = None) -> Tuple[CrawlerConfig, Dict[str, Any], Dict[str, str]]:
    """Browser form (+ new secret values) → validated CrawlerConfig, cleaned form, secrets to store."""
    secrets: Dict[str, str] = {}

    def secret(field: Dict[str, Any], ref: str) -> str:
        new = str(field.get("value") or "")
        old = stored.get(str(field.get("ref") or "")) or stored.get(ref) or incoming_secrets.get(ref, "")
        val = new or old
        if val:
            secrets[ref] = val
        return val

    roles_cfg: List[RoleConfig] = []
    clean_roles = []
    labels = set()
    for idx, r in enumerate(form.get("roles") or []):
        label = str(r.get("label") or "").strip()
        if not label:
            raise ConsoleError(f"Role #{idx + 1}: thiếu tên role")
        if label.lower() in labels:
            raise ConsoleError(f"Tên role '{label}' bị trùng")
        labels.add(label.lower())
        auth = r.get("auth") or "none"
        kw: Dict[str, Any] = {"label": label, "privilege_rank": idx,
                              "account_ref": str(r.get("account_ref") or "").strip(),
                              "session_check_url": (str(r.get("session_check_url") or "").strip() or None),
                              "tag_headers": _kv(r.get("tag_headers"))}
        clean = {"label": label, "account_ref": kw["account_ref"], "auth": auth,
                 "session_check_url": kw["session_check_url"] or "", "tag_headers": kw["tag_headers"],
                 "login_url": "", "username": "", "password": {"ref": "", "set": False}, "headers": [], "cookies": []}
        if auth == "password":
            ref = _secret_ref(label, "PASSWORD")
            pw = secret(r.get("password") or {}, ref)
            if not str(r.get("username") or "").strip() or not pw:
                raise ConsoleError(f"Role '{label}': cần username và mật khẩu")
            login = {"login_url": str(r.get("login_url") or "").strip() or None,
                     "username": str(r.get("username")).strip(), "password": pw}
            for f in SELECTOR_FIELDS:
                if str(r.get(f) or "").strip():
                    login[f] = str(r.get(f)).strip()
            kw["login"] = LoginConfig(**login)
            clean.update(login_url=login["login_url"] or "", username=login["username"],
                         password={"ref": ref, "set": True}, **{f: str(r.get(f) or "").strip() for f in SELECTOR_FIELDS})
        elif auth in ("token", "cookie"):
            headers, cookies = {}, []
            for h in r.get("headers") or []:
                name = str(h.get("name") or "").strip()
                if name:
                    ref = _secret_ref(label, "H", name)
                    headers[name] = secret(h, ref)
                    clean["headers"].append({"name": name, "ref": ref, "set": bool(headers[name])})
            for c in r.get("cookies") or []:
                name = str(c.get("name") or "").strip()
                if name:
                    ref = _secret_ref(label, "C", name)
                    cookies.append({"name": name, "value": secret(c, ref)})
                    clean["cookies"].append({"name": name, "ref": ref, "set": bool(cookies[-1]["value"])})
            if not any(headers.values()) and not any(c["value"] for c in cookies):
                raise ConsoleError(f"Role '{label}': cần ít nhất một header hoặc cookie phiên")
            kw["extra_headers"] = {k: v for k, v in headers.items() if v}
            kw["cookies"] = [c for c in cookies if c["value"]]
        roles_cfg.append(RoleConfig(**kw))
        clean_roles.append(clean)
    if not roles_cfg:
        raise ConsoleError("Cần ít nhất một role")

    budget = dict(form.get("budget") or {})
    preset = form.get("budget_preset")
    if preset in PRESETS:
        budget.update(PRESETS[preset])
    data = (base.model_dump() if base else {})
    data.update({
        "target_url": str(form.get("target_url") or "").strip(),
        "scope_hosts": [str(h).strip() for h in form.get("scope_hosts") or [] if str(h).strip()],
        "write_mode": form.get("write_mode") or "capture_only",
        "roles": [r.model_dump() for r in roles_cfg],
        "tagging": {**(data.get("tagging") or {}), **{
            "role_header": (form.get("tagging") or {}).get("role_header") or "X-Role-Tag",
            "account_header": (form.get("tagging") or {}).get("account_header") or "X-Account-Tag",
            "static_headers": _kv((form.get("tagging") or {}).get("static_headers"))}},
        "budget": {**(data.get("budget") or BudgetConfig().model_dump()), **{k: int(v) for k, v in budget.items()}},
        "coverage": {**(data.get("coverage") or {}), **(form.get("coverage") or {})},
    })
    try:
        cfg = CrawlerConfig.model_validate(data)
    except Exception as exc:
        msg = str(exc).split("\n")
        raise ConsoleError("Cấu hình không hợp lệ: " + " ".join(m.strip() for m in msg[:4]))
    clean_form = {k: v for k, v in form.items() if k not in ("roles", "budget_preset")}
    clean_form.update({"roles": clean_roles, "target_url": cfg.target_url, "budget": {
        k: getattr(cfg.budget, k) for k in ("max_time_seconds", "max_states", "max_actions", "max_depth")}})
    return cfg, clean_form, secrets


# ---------------------------------------------------------------------------- storage


class ConsoleStore:
    def __init__(self, directory: Path, seed_config: Optional[Path] = None) -> None:
        self.dir = directory
        self.seed_config = seed_config
        self.form_path = directory / "form.json"
        self.secrets_path = directory / "secrets.json"

    def _read(self) -> Tuple[Dict[str, Any], Dict[str, str]]:
        form = json.loads(self.form_path.read_text(encoding="utf-8"))
        secrets = json.loads(self.secrets_path.read_text(encoding="utf-8")) if self.secrets_path.exists() else {}
        return form, secrets

    def _write(self, form: Dict[str, Any], secrets: Dict[str, str]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.form_path.write_text(json.dumps(form, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp = self.secrets_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(secrets, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.secrets_path)

    def load(self) -> Optional[CrawlerConfig]:
        """Saved console config, else seed from the mounted YAML (once), else None."""
        if self.form_path.exists():
            form, secrets = self._read()
            cfg, _f, _s = form_to_config(form, {}, secrets)
            return cfg
        if self.seed_config and self.seed_config.exists():
            cfg = load_config(self.seed_config)
            form, secrets = config_to_form(cfg)
            self._write(form, secrets)
            return cfg
        return None

    def form(self) -> Dict[str, Any]:
        if not self.form_path.exists():
            return {}
        form, _ = self._read()
        return form

    def save(self, form: Dict[str, Any], base: Optional[CrawlerConfig] = None) -> CrawlerConfig:
        stored = self._read()[1] if self.form_path.exists() else {}
        cfg, clean, secrets = form_to_config(form, {}, stored, base)
        self._write(clean, secrets)
        return cfg


# ---------------------------------------------------------------------------- HTTP routes


def build_console_routes(session, store: ConsoleStore, password: str):
    from starlette.requests import Request
    from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
    from starlette.routing import Route

    key = hashlib.sha256(("mythcrawl-ui:" + password).encode()).hexdigest()
    html_path = Path(__file__).parent / "static" / "console.html"

    def authed(request: Request) -> bool:
        return bool(password) and hmac.compare_digest(request.cookies.get("mc_ui", ""), key)

    def deny():
        return JSONResponse({"error": "Chưa đăng nhập"}, status_code=401)

    async def page(_request: Request):
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    async def root(_request: Request):
        return RedirectResponse("/ui")

    async def login(request: Request):
        body = await request.json()
        if not password:
            return JSONResponse({"error": "Chưa đặt mật khẩu console (SCOPEWEAVER_ADMIN_PASSWORD)"}, status_code=503)
        if not hmac.compare_digest(str(body.get("password", "")), password):
            return JSONResponse({"error": "Sai mật khẩu"}, status_code=403)
        resp = JSONResponse({"ok": True})
        resp.set_cookie("mc_ui", key, httponly=True, samesite="strict", max_age=12 * 3600)
        return resp

    async def get_config(request: Request):
        if not authed(request):
            return deny()
        form = store.form()
        cfg = session.base_config
        ports = [{"role": r.label, "container_port": session.port_base + i, "host_port_hint": 18081 + i}
                 for i, r in enumerate(cfg.ordered_roles())] if cfg else []
        return JSONResponse({"form": form, "ports": ports, "presets": list(PRESETS)})

    async def put_config(request: Request):
        if not authed(request):
            return deny()
        form = await request.json()
        try:
            cfg = store.save(form, session.base_config)
        except ConsoleError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        warnings = []
        if session.roles:
            await session.stop()
            warnings.append("Phiên crawl đang chạy đã được đóng để dùng cấu hình mới.")
        session.base_config = cfg
        session.forget_saved_sessions()
        warnings += await asyncio.to_thread(_refresh_scopeweaver_rule, cfg)
        return JSONResponse({"ok": True, "warnings": warnings, "form": store.form()})

    async def test_login(request: Request):
        if not authed(request):
            return deny()
        if session.base_config is None:
            return JSONResponse({"error": "Chưa có cấu hình"}, status_code=400)
        try:
            res = await session.start(restart=True, fresh_login=True)
        except Exception as exc:
            return JSONResponse({"error": f"{type(exc).__name__}: {exc}"}, status_code=500)
        return JSONResponse(res)

    async def status(request: Request):
        if not authed(request):
            return deny()
        runs = []
        for d in sorted(session.workdir.glob("run-*"), reverse=True)[:15]:
            x = d / "mythcrawl_report.xlsx"
            runs.append({"run": d.name, "excel": x.exists()})
        return JSONResponse({"session": session.status(), "runs": runs})

    async def screenshot(request: Request):
        if not authed(request):
            return deny()
        run, name = request.path_params["run"], request.path_params["name"]
        if not re.fullmatch(r"run-[0-9-]+", run) or not re.fullmatch(r"login_fail_[\w.-]+\.png", name):
            return JSONResponse({"error": "bad path"}, status_code=400)
        path = session.workdir / run / name
        if not path.exists():
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(path, media_type="image/png")

    async def excel(request: Request):
        if not authed(request):
            return deny()
        run = request.path_params["run"]
        if not re.fullmatch(r"run-[0-9-]+", run):
            return JSONResponse({"error": "bad run"}, status_code=400)
        path = session.workdir / run / "mythcrawl_report.xlsx"
        if not path.exists():
            return JSONResponse({"error": "Chưa có báo cáo"}, status_code=404)
        return FileResponse(path, filename=f"mythcrawl_{run}.xlsx")

    return [
        Route("/", root),
        Route("/ui", page),
        Route("/ui/api/login", login, methods=["POST"]),
        Route("/ui/api/config", get_config, methods=["GET"]),
        Route("/ui/api/config", put_config, methods=["PUT"]),
        Route("/ui/api/test-login", test_login, methods=["POST"]),
        Route("/ui/api/status", status, methods=["GET"]),
        Route("/ui/api/report/{run}", excel, methods=["GET"]),
        Route("/ui/api/shot/{run}/{name}", screenshot, methods=["GET"]),
    ]


def _refresh_scopeweaver_rule(cfg: CrawlerConfig) -> List[str]:
    """Keep ScopeWeaver's 'block Bash/curl to the target' rule in sync with the new target/scope (best effort)."""
    url, pw = os.environ.get("SCOPEWEAVER_URL", ""), os.environ.get("SCOPEWEAVER_ADMIN_PASSWORD", "")
    if not url or not pw:
        return []
    try:
        from mythcrawl.serve.sw_bootstrap import ScopeWeaverAdmin, bypass_rule

        sw = ScopeWeaverAdmin(url, pw, timeout=10)
        sw.login()
        from urllib.parse import urlparse

        rule = bypass_rule([urlparse(cfg.target_url).hostname or ""] + [h.split(":")[0] for h in cfg.scope_hosts])
        if rule:
            sw.upsert_rule(rule)
        return []
    except Exception as exc:
        return [f"Chưa cập nhật được rule chặn curl trong ScopeWeaver: {type(exc).__name__}"]
