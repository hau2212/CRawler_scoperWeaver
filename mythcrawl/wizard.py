"""Interactive step-by-step setup (`mythcrawl init`): domain -> roles/accounts -> tags -> Burp -> safety/coverage
-> Weaver (AI) -> budget -> save YAML -> (optionally) run.

The wizard and the YAML file are two views of the same `CrawlerConfig`:
- `mythcrawl init` writes a normal config file that `mythcrawl scan -c` reads;
- `mythcrawl init --from config.yaml` re-opens a file and uses its values as defaults (edit mode).
Passwords are kept out of the file by default: the YAML stores `${MC_PASS_<ROLE>}` and the real value is read
from the environment at scan time (only kept in memory when the scan starts right after the wizard).
"""

from __future__ import annotations

import asyncio
import re
import socket
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

import yaml
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

from mythcrawl.config import (
    BudgetConfig,
    CoverageConfig,
    CrawlerConfig,
    LoginConfig,
    RoleConfig,
    TaggingConfig,
    WeaverConfig,
    WriteMode,
    expand_env_refs,
)

console = Console()

BUDGET_PRESETS: Dict[str, Dict[str, Any]] = {
    "nhanh": dict(max_time_seconds=180, max_states=40, max_actions=120, max_depth=4),
    "vua": dict(max_time_seconds=600, max_states=150, max_actions=500, max_depth=6),
    "ky": dict(max_time_seconds=1800, max_states=500, max_actions=2000, max_depth=8),
}
STEPS = ["Mục tiêu", "Role & tài khoản", "Tag", "Burp / proxy", "An toàn & độ phủ", "Weaver (AI)", "Ngân sách"]


class Asker:
    """Prompt backend (rich). Tests replace it with a scripted one."""

    def ask(self, text: str, default: Optional[str] = None, password: bool = False,
            choices: Optional[Sequence[str]] = None) -> str:
        kwargs: Dict[str, Any] = dict(password=password, choices=list(choices) if choices else None,
                                      show_default=not password)
        if default is not None:
            kwargs["default"] = default
        return str(Prompt.ask(text, **kwargs) or "")

    def confirm(self, text: str, default: bool = True) -> bool:
        return Confirm.ask(text, default=default)


class ScriptedAsker(Asker):
    """Feeds answers from a list; `None` (or running out) means "accept the default"."""

    def __init__(self, answers: Sequence[Optional[str]]) -> None:
        self.answers = list(answers)
        self.prompts: List[str] = []

    def _next(self) -> Optional[str]:
        return self.answers.pop(0) if self.answers else None

    def ask(self, text: str, default: Optional[str] = None, password: bool = False,
            choices: Optional[Sequence[str]] = None) -> str:
        self.prompts.append(text)
        ans = self._next()
        value = default if ans is None else ans
        if choices and value not in choices:
            raise ValueError(f"{text}: {value!r} không thuộc {list(choices)}")
        return value or ""

    def confirm(self, text: str, default: bool = True) -> bool:
        self.prompts.append(text)
        ans = self._next()
        if ans is None:
            return default
        return ans.strip().lower() in ("y", "yes", "c", "co", "có", "1", "true")


def _env_name_for(label: str) -> str:
    return "MC_PASS_" + re.sub(r"[^A-Za-z0-9]", "_", label).upper()


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "_", text).upper()


def _secret(value: str, env_name: str, store_env: bool, env_vars: Dict[str, str]) -> str:
    """Return what goes into the YAML file: the value itself, or a `${ENV}` reference (value kept in env_vars)."""
    if not value or not store_env or value.startswith("${"):
        return value
    env_vars[env_name] = value
    return "${" + env_name + "}"


def _parse_eq_list(text: str) -> Dict[str, str]:
    """`a=1; b=2` -> {"a": "1", "b": "2"} (values may contain '=')."""
    out: Dict[str, str] = {}
    for chunk in (text or "").split(";"):
        if "=" in chunk:
            k, v = chunk.split("=", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


def _parse_cookie_str(text: str) -> List[Dict[str, str]]:
    return [{"name": k, "value": v} for k, v in _parse_eq_list(text).items()]


def _parse_kv_list(text: str) -> Dict[str, str]:
    """`X-A: 1; X-B: 2` -> {"X-A": "1", "X-B": "2"}"""
    out: Dict[str, str] = {}
    for chunk in re.split(r"[;\n]", text or ""):
        if ":" in chunk:
            k, v = chunk.split(":", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


def _fmt_kv(d: Dict[str, str]) -> str:
    return "; ".join(f"{k}: {v}" for k, v in d.items())


def _proxy_reachable(proxy: str) -> bool:
    parsed = urlparse(proxy)
    if not parsed.hostname or not parsed.port:
        return False
    try:
        with socket.create_connection((parsed.hostname, parsed.port), timeout=2):
            return True
    except OSError:
        return False


def _step(idx: int) -> None:
    console.print()
    console.rule(f"[bold cyan]Bước {idx + 1}/{len(STEPS)} · {STEPS[idx]}[/bold cyan]")


def run_wizard(
    base: Optional[CrawlerConfig] = None,
    asker: Optional[Asker] = None,
    check_login: Optional[Callable[[CrawlerConfig], Dict[str, Tuple[bool, str]]]] = None,
    check_weaver: Optional[Callable[[str], bool]] = None,
    manual_login: Optional[Callable[[CrawlerConfig, str], bool]] = None,
) -> Tuple[CrawlerConfig, CrawlerConfig, Dict[str, str]]:
    """Ask everything step by step.

    Returns (file_config, runtime_config, env_vars):
      file_config    — what is written to YAML (passwords may be `${MC_PASS_...}` references)
      runtime_config — same, with real passwords (only used if the scan starts right away)
      env_vars       — env var name -> value the user must export before re-running from the file
    """
    a = asker or Asker()
    b = base

    console.print(Panel.fit(
        "[bold]MythCrawl · cấu hình từng bước[/bold]\n"
        "Nhập thông tin domain, role, tài khoản và tag. Cuối cùng tool lưu ra file YAML (dùng lại với "
        "[cyan]mythcrawl scan -c[/cyan]) và có thể chạy luôn.\n"
        "Quy trình chạy: [green]1. thuật toán crawl[/green] → [magenta]2. Weaver (AI) xử lý chỗ thuật toán bỏ dở[/magenta].\n"
        "Nhấn Enter để giữ giá trị mặc định trong (ngoặc).",
        border_style="cyan",
    ))

    # ---------------------------------------------------------------- 1. target
    _step(0)
    while True:
        target = a.ask("URL ứng dụng (vd https://app.example.com)", default=b.target_url if b else None)
        parsed = urlparse(target.strip())
        if parsed.scheme in ("http", "https") and parsed.netloc:
            target = target.strip()
            break
        console.print("[red]URL phải có http:// hoặc https:// và tên miền.[/red]")
    host = parsed.netloc.lower()
    default_extra = ""
    if b:
        default_extra = ", ".join(h for h in b.scope_hosts if h not in (host, "www." + host, host.removeprefix("www.")))
    extra = a.ask("Host khác thuộc scope (vd api.example.com, *.example.com) — cách nhau dấu phẩy, bỏ trống nếu không",
                  default=default_extra)
    scope_hosts = [h.strip() for h in extra.split(",") if h.strip()]

    # ---------------------------------------------------------------- 2. roles
    _step(1)
    console.print("Nhập role theo thứ tự [bold]quyền cao → thấp[/bold] (role đầu tiên = quyền cao nhất).")
    base_roles = list(b.ordered_roles()) if b else []
    n_default = str(len(base_roles) or 2)
    n_roles = int(a.ask("Số role cần crawl", default=n_default))
    roles: List[RoleConfig] = []
    runtime_roles: List[RoleConfig] = []
    env_vars: Dict[str, str] = {}
    manual_roles: List[str] = []
    default_login_url = target.rstrip("/") + "/login"
    for i in range(n_roles):
        br = base_roles[i] if i < len(base_roles) else None
        console.print(f"\n[bold]Role {i + 1}/{n_roles}[/bold]")
        label = a.ask("  Tên role (vd admin, staff, user)",
                      default=br.label if br else ("admin" if i == 0 else f"role{i + 1}"))
        method_default = {"login": "matkhau", "session": "token", "manual": "thucong", "none": "khong"}[
            br.auth_method() if br else "login"
        ]
        console.print(
            "  Cách xác thực: [bold]matkhau[/bold] = tool tự điền username/password · "
            "[bold]token[/bold] = dán header (JWT/Bearer), cookie phiên hoặc token localStorage (SSO/MFA/captcha) · "
            "[bold]thucong[/bold] = mở trình duyệt để bạn tự đăng nhập (SSO/MFA), tool lưu phiên lại · "
            "[bold]khong[/bold] = không đăng nhập"
        )
        method = a.ask("  Cách xác thực", default=method_default, choices=["matkhau", "token", "thucong", "khong"])
        login: Optional[LoginConfig] = None
        runtime_login: Optional[LoginConfig] = None
        account_ref = br.account_ref if br else ""
        session_kwargs: Dict[str, Any] = {}
        runtime_session_kwargs: Dict[str, Any] = {}
        if method == "matkhau":
            bl = br.login if br and br.login else LoginConfig(login_url=default_login_url)
            username = a.ask("  Tài khoản (username / email)", default=bl.username)
            existing_pw = bl.password or ""
            pw_hint = " (Enter = giữ như cũ)" if existing_pw else ""
            password = a.ask(f"  Mật khẩu{pw_hint}", default=existing_pw or None, password=True)
            login_url = a.ask("  URL trang đăng nhập", default=bl.login_url or default_login_url)
            custom_sel = a.confirm(
                "  Tự khai CSS selector của form đăng nhập? (No = dùng bộ chọn tự dò mặc định)",
                default=bool(br and br.login and br.login.username_selector != LoginConfig().username_selector),
            )
            sel = {}
            if custom_sel:
                sel["username_selector"] = a.ask("    Ô username", default=bl.username_selector)
                sel["password_selector"] = a.ask("    Ô mật khẩu", default=bl.password_selector)
                sel["submit_selector"] = a.ask("    Nút đăng nhập", default=bl.submit_selector)
                marker = a.ask("    Selector chỉ xuất hiện khi đã đăng nhập (bỏ trống = kiểm tra URL không còn 'login')",
                               default=bl.success_marker_selector or "")
                sel["success_marker_selector"] = marker or None
            store_env = a.confirm(
                "  Lưu mật khẩu bằng biến môi trường thay vì ghi thẳng vào file? (khuyên dùng)",
                default=not (existing_pw and not existing_pw.startswith("${")),
            )
            file_pw = _secret(password, _env_name_for(label), store_env, env_vars)
            common = dict(login_url=login_url, username=username, **sel)
            login = LoginConfig(password=file_pw, **common)
            runtime_login = LoginConfig(password=expand_env_refs(password), **common)
            account_ref = username or label
        elif method == "token":
            console.print("  Dán giá trị lấy từ trình duyệt đã đăng nhập (DevTools → Network / Application). "
                          "Nhập sẽ bị ẩn; bỏ trống mục nào không dùng.")
            account_ref = a.ask("  Tên tài khoản (để ghi vào tag)", default=account_ref or label)
            keep = " (Enter = giữ như cũ)"
            old_h = _fmt_kv(br.extra_headers) if br else ""
            headers = _parse_kv_list(a.ask("  Header phiên, vd 'Authorization: Bearer eyJ...; X-Api-Key: abc'"
                                           + (keep if old_h else ""), default=old_h or "", password=True))
            old_c = "; ".join(f"{c['name']}={c['value']}" for c in br.cookies) if br else ""
            cookies = _parse_cookie_str(a.ask("  Cookie phiên, vd 'SESSION=abc; csrftoken=xyz'"
                                              + (keep if old_c else ""), default=old_c or "", password=True))
            old_ls = "; ".join(f"{k}={v}" for k, v in br.local_storage.items()) if br else ""
            local_storage = _parse_eq_list(a.ask("  Token trong localStorage, vd 'access_token=eyJ...'"
                                                 + (keep if old_ls else ""), default=old_ls or "", password=True))
            if not (headers or cookies or local_storage):
                console.print("  [yellow]! Chưa nhập header/cookie/token nào — role này sẽ chạy như khách.[/yellow]")
            check_url = a.ask("  API kiểm tra phiên còn hạn (vd /api/me) — bỏ trống nếu không",
                              default=(br.session_check_url or "") if br else "")
            store_env = a.confirm("  Lưu token/cookie bằng biến môi trường thay vì ghi vào file? (khuyên dùng)",
                                  default=True)
            base_env = _env_name_for(label).replace("MC_PASS_", "MC_TOKEN_")
            file_headers = {k: _secret(v, f"{base_env}_{_slug(k)}", store_env, env_vars) for k, v in headers.items()}
            file_cookies = [{"name": c["name"], "value": _secret(c["value"], f"{base_env}_COOKIE_{_slug(c['name'])}",
                                                                store_env, env_vars)} for c in cookies]
            file_ls = {k: _secret(v, f"{base_env}_LS_{_slug(k)}", store_env, env_vars) for k, v in local_storage.items()}
            session_kwargs = dict(extra_headers=file_headers, cookies=file_cookies, local_storage=file_ls,
                                  session_check_url=check_url or None)
            runtime_session_kwargs = dict(
                extra_headers=expand_env_refs(headers), cookies=expand_env_refs(cookies),
                local_storage=expand_env_refs(local_storage), session_check_url=check_url or None,
            )
        elif method == "thucong":
            console.print("  Tool sẽ mở trình duyệt thật; bạn đăng nhập (SSO, MFA, captcha...) rồi bấm Enter, "
                          "tool lưu phiên vào file và dùng lại khi crawl.")
            account_ref = a.ask("  Tên tài khoản (để ghi vào tag)", default=account_ref or label)
            check_url = a.ask("  API kiểm tra phiên còn hạn (vd /api/me) — bỏ trống nếu không",
                              default=(br.session_check_url or "") if br else "")
            session_kwargs = runtime_session_kwargs = dict(manual_login=True, session_check_url=check_url or None)
            manual_roles.append(label)
        tag_default = _fmt_kv(br.tag_headers) if br else ""
        role_tags = _parse_kv_list(a.ask("  Tag riêng cho role này (vd X-Ticket: PA-12) — bỏ trống nếu không",
                                         default=tag_default))
        role_kwargs = dict(
            label=label,
            privilege_rank=i,
            account_ref=account_ref or label,
            tag_headers=role_tags,
            proxy=br.proxy if br else None,
            start_urls=list(br.start_urls) if br else [],
        )
        roles.append(RoleConfig(login=login, **role_kwargs, **session_kwargs))
        runtime_roles.append(RoleConfig(login=runtime_login, **role_kwargs, **runtime_session_kwargs))

    # ---------------------------------------------------------------- 3. tags
    _step(2)
    bt = b.tagging if b else TaggingConfig()
    console.print("Tag do crawler gắn vào [bold]mọi[/bold] request trong scope (ghi đè, AI không đụng tới).")
    role_header = a.ask("Header ghi tên role", default=bt.role_header)
    account_header = a.ask("Header ghi tài khoản", default=bt.account_header)
    static_headers = _parse_kv_list(a.ask(
        "Header cố định của quy trình hiện tại (vd X-Pentest-Team: red; X-Project: PA-2026) — bỏ trống nếu không",
        default=_fmt_kv(bt.static_headers),
    ))
    tagging = TaggingConfig(role_header=role_header, account_header=account_header, static_headers=static_headers)

    # ---------------------------------------------------------------- 4. burp
    _step(3)
    burp = a.ask("Proxy Burp (vd http://127.0.0.1:8080) — bỏ trống nếu không dùng",
                 default=(b.upstream_proxy or "") if b else "")
    burp = burp.strip() or None
    if burp:
        if _proxy_reachable(burp):
            console.print(f"[green]✓ Kết nối được {burp}[/green]")
        else:
            console.print(f"[yellow]! Chưa kết nối được {burp} — nhớ bật Burp trước khi chạy.[/yellow]")
        if n_roles > 1 and a.confirm("Mỗi tài khoản đi qua một cổng proxy riêng (vd 8081, 8082...)?", default=False):
            port0 = urlparse(burp).port or 8080
            for i, (r, rr) in enumerate(zip(roles, runtime_roles)):
                p = a.ask(f"  Proxy cho role {r.label}", default=f"http://127.0.0.1:{port0 + 1 + i}")
                r.proxy = rr.proxy = p

    # ---------------------------------------------------------------- 5. safety + coverage
    _step(4)
    wm_default = b.write_mode.value if b else WriteMode.CAPTURE_ONLY.value
    console.print("capture_only = request ghi bị giữ lại (không tới server) · read_only = bỏ qua thao tác ghi · "
                  "active = gửi thật (chỉ dùng trên lab/staging được phép)")
    write_mode = WriteMode(a.ask("Chế độ ghi dữ liệu", default=wm_default,
                                 choices=[m.value for m in WriteMode]))
    bc = b.coverage if b else CoverageConfig()
    max_rounds = int(a.ask("Số vòng crawl tối đa mỗi role (vòng sau đi tiếp vào route/API còn thiếu)",
                           default=str(bc.max_rounds)))
    probe = a.confirm("Gọi thử trực tiếp GET chỉ thấy trong JS/OpenAPI? (tăng độ phủ; hỏi mentor trước với target thật)",
                      default=bc.probe_ghost_get)
    coverage = CoverageConfig(max_rounds=max_rounds, probe_ghost_get=probe, stable_rounds=bc.stable_rounds)

    # ---------------------------------------------------------------- 6. weaver
    _step(5)
    bw = b.weaver if b else WeaverConfig()
    console.print("Weaver (AI) chạy [bold]sau[/bold] thuật toán, chỉ ở những chỗ thuật toán đánh dấu "
                  "(form không qua validate, nút chưa rõ nghĩa). Demo không có LLM key: [cyan]mythcrawl weaver-mock[/cyan].")
    use_ai = a.confirm("Bật Weaver (AI)?", default=bw.enabled)
    weaver = WeaverConfig(**{**bw.model_dump(), "enabled": use_ai})
    if use_ai:
        from mythcrawl.weaver.bridge import load_saved_credentials

        saved = load_saved_credentials()
        weaver.server_url = a.ask("Địa chỉ Weaver gateway",
                                  default=bw.server_url if b else (saved.get("server_url") or bw.server_url))
        key = a.ask("API key của gateway (Enter = dùng key đã lưu bằng `mythcrawl auth`)",
                    default=bw.api_key or None, password=True)
        weaver.api_key = key or ""
        weaver.phase = "after"
        if check_weaver is not None:
            if check_weaver(weaver.server_url):
                console.print(f"[green]✓ Weaver trả lời tại {weaver.server_url}[/green]")
            else:
                console.print(f"[yellow]! Chưa kết nối được {weaver.server_url} — khi chạy sẽ chỉ dùng thuật toán.[/yellow]")

    # ---------------------------------------------------------------- 7. budget
    _step(6)
    preset = a.ask("Ngân sách mỗi role: nhanh (3 phút) / vua (10 phút) / ky (30 phút)", default="nhanh",
                   choices=list(BUDGET_PRESETS))
    budget = BudgetConfig(**{**(b.budget.model_dump() if b else {}), **BUDGET_PRESETS[preset]})
    output_dir = a.ask("Thư mục kết quả", default=b.output_dir if b else "./output")

    common_cfg = dict(
        target_url=target,
        scope_hosts=scope_hosts,
        write_mode=write_mode,
        output_dir=output_dir,
        tagging=tagging,
        upstream_proxy=burp,
        coverage=coverage,
        weaver=weaver,
        budget=budget,
        headless=b.headless if b else True,
        capture_screenshots=b.capture_screenshots if b else False,
    )
    file_cfg = CrawlerConfig(roles=roles, **common_cfg)
    runtime_cfg = CrawlerConfig(roles=runtime_roles, **common_cfg)

    for lbl in manual_roles:
        if manual_login is not None and a.confirm(f"Mở trình duyệt để đăng nhập thủ công cho role '{lbl}' ngay?",
                                                  default=True):
            ok = manual_login(runtime_cfg, lbl)
            console.print(f"  {'[green]✓ Đã lưu phiên' if ok else '[red]✗ Chưa lưu được phiên'}[/] cho {lbl}")
        else:
            console.print(f"  [yellow]Nhớ chạy trước khi crawl:[/yellow] [cyan]mythcrawl login -c <file> --role {lbl}[/cyan]")

    if check_login is not None and any(r.auth_method() != "none" for r in runtime_roles) and a.confirm(
        "Thử đăng nhập / kiểm tra phiên từng tài khoản ngay bây giờ?", default=True
    ):
        results = check_login(runtime_cfg)
        for lbl, (ok, msg) in results.items():
            console.print(f"  {'[green]✓' if ok else '[red]✗'} {lbl}[/]: {msg}")

    print_config_summary(file_cfg)
    return file_cfg, runtime_cfg, env_vars


def print_config_summary(cfg: CrawlerConfig) -> None:
    tbl = Table(title="Tóm tắt cấu hình", show_lines=False)
    tbl.add_column("Mục", style="bold")
    tbl.add_column("Giá trị")
    tbl.add_row("Mục tiêu", cfg.target_url)
    tbl.add_row("Scope", ", ".join(cfg.scope_hosts))
    for r in cfg.ordered_roles():
        tags = cfg.tag_headers_for_role(r)
        method = r.auth_method()
        acc = {
            "login": f"{r.login.username if r.login else ''} (tool tự đăng nhập)",
            "session": "dùng header/cookie/token có sẵn (bỏ qua đăng nhập)",
            "manual": "đăng nhập thủ công, dùng lại phiên đã lưu",
            "none": "(không đăng nhập)",
        }[method]
        tbl.add_row(f"Role R{r.privilege_rank} · {r.label}", f"{acc}\n tag → {_fmt_kv(tags)}"
                    + (f"\n proxy → {r.proxy}" if r.proxy else ""))
    tbl.add_row("Burp", cfg.upstream_proxy or "(không)")
    tbl.add_row("Chế độ ghi", cfg.write_mode.value)
    tbl.add_row("Độ phủ", f"tối đa {cfg.coverage.max_rounds} vòng, gọi thử ghost: "
                          f"{'có' if cfg.coverage.probe_ghost_get else 'không'}")
    tbl.add_row("Weaver (AI)", f"{cfg.weaver.server_url} (chạy sau thuật toán)" if cfg.weaver.enabled else "tắt")
    tbl.add_row("Ngân sách / role", f"{cfg.budget.max_time_seconds}s, {cfg.budget.max_states} state, "
                                    f"{cfg.budget.max_actions} thao tác")
    console.print(tbl)


def config_to_yaml_dict(cfg: CrawlerConfig) -> Dict[str, Any]:
    """Compact, human-editable YAML: only non-default values, without auto-derived fields."""
    data = cfg.model_dump(mode="json", exclude_defaults=True)
    data = {"target_url": cfg.target_url, **{k: v for k, v in data.items() if k != "target_url"}}
    auto_scope = {urlparse(cfg.target_url).netloc.lower()}
    data["scope_hosts"] = [h for h in cfg.scope_hosts if h not in auto_scope and not h.startswith("www.")] or None
    roles = []
    for r in cfg.ordered_roles():
        rd = r.model_dump(mode="json", exclude_defaults=True)
        rd["label"], rd["privilege_rank"] = r.label, r.privilege_rank
        default_state = str(Path(cfg.output_dir) / "sessions" / f"{r.label.lower()}_state.json")
        if rd.get("storage_state_path") == default_state:
            rd.pop("storage_state_path")
        if r.login and r.login.username and rd.get("account_ref") == r.login.username:
            rd.pop("account_ref")
        roles.append({"label": rd.pop("label"), "privilege_rank": rd.pop("privilege_rank"), **rd})
    data["roles"] = roles
    if cfg.upstream_proxy:
        data["upstream_proxy"] = cfg.upstream_proxy
    return {k: v for k, v in data.items() if v not in (None, {}, [])}


def save_config_yaml(cfg: CrawlerConfig, path: Path, env_vars: Dict[str, str]) -> Path:
    header = [
        "# MythCrawl config — tạo bởi `mythcrawl init` (sửa tay được; mở lại bằng `mythcrawl init --from <file>`)",
        "# Chạy: mythcrawl scan -c " + str(path) + " --no-llm   (bỏ --no-llm để dùng Weaver)",
    ]
    if env_vars:
        header.append("# Mật khẩu nằm trong biến môi trường, đặt trước khi chạy: " + ", ".join(env_vars))
    body = yaml.safe_dump(config_to_yaml_dict(cfg), sort_keys=False, allow_unicode=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(header) + "\n" + body, encoding="utf-8")
    return path


def check_logins_live(cfg: CrawlerConfig) -> Dict[str, Tuple[bool, str]]:
    """Open a browser and verify each role's way in (script login / supplied session / saved manual session)."""
    from mythcrawl.browser.driver import BrowserDriver
    from mythcrawl.logging_utils import JsonlLogger
    from mythcrawl.network.capture import NetworkCaptureManager

    async def _run() -> Dict[str, Tuple[bool, str]]:
        out: Dict[str, Tuple[bool, str]] = {}
        out_dir = Path(cfg.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        logger = JsonlLogger(out_dir / "login_check.jsonl")
        driver = BrowserDriver(cfg, logger)
        await driver.start()
        try:
            for role in cfg.ordered_roles():
                method = role.auth_method()
                if method == "none":
                    out[role.label] = (True, "không cần đăng nhập")
                    continue
                if method == "manual" and not Path(role.storage_state_path or "").exists():
                    out[role.label] = (False, f"chưa có phiên — chạy `mythcrawl login --role {role.label}`")
                    continue
                context, page = await driver.create_role_context(role, load_existing_state=(method != "login"))
                try:
                    if method == "login":
                        ok = await driver.perform_login(context, page, role)
                        if ok:
                            await driver.save_storage_state(context, role)
                        out[role.label] = (ok, "đăng nhập thành công" if ok else
                                           f"không xác nhận được đăng nhập (đang ở {page.url}) — kiểm tra selector/mật khẩu")
                        continue
                    # session / manual: inject headers through the same route guard the crawl uses
                    cap = NetworkCaptureManager(cfg, role.label, logger, out_dir / f"login_check_{role.label}.jsonl",
                                                tag_headers=cfg.tag_headers_for_role(role),
                                                auth_headers=role.extra_headers)
                    await cap.attach(context, page)
                    await driver.navigate_safely(page, cfg.target_url)
                    if not role.session_check_url:
                        out[role.label] = (True, "đã nạp phiên (không có URL kiểm tra nên chưa xác nhận được còn hạn)")
                        continue
                    from urllib.parse import urljoin

                    url = urljoin(cfg.target_url.rstrip("/") + "/", role.session_check_url)
                    status = int(await page.evaluate(
                        "(u) => fetch(u, {credentials: 'include'}).then(r => r.status).catch(() => 0)", url))
                    ok = 200 <= status < 300
                    out[role.label] = (ok, f"{role.session_check_url} → HTTP {status}"
                                       + ("" if ok else " — token/cookie sai hoặc hết hạn"))
                except Exception as exc:  # pragma: no cover - surfaced to the user
                    out[role.label] = (False, str(exc)[:160])
                finally:
                    await context.close()
        finally:
            await driver.close()
        return out

    return asyncio.run(_run())


def manual_login_live(cfg: CrawlerConfig, role_label: str, wait: Optional[Callable[[], Any]] = None) -> bool:
    """Open a VISIBLE browser for this role, let the human log in (SSO / MFA / captcha), then save the session
    (cookies + localStorage) to the role's storage_state_path. The scope guard is NOT installed here on purpose:
    SSO identity providers live on other hosts."""
    from mythcrawl.browser.driver import BrowserDriver
    from mythcrawl.logging_utils import JsonlLogger

    role = next(r for r in cfg.roles if r.label == role_label)
    visible = cfg.model_copy(update={"headless": False})

    async def _run() -> bool:
        driver = BrowserDriver(visible, JsonlLogger(Path(cfg.output_dir) / "manual_login.jsonl"))
        await driver.start()
        try:
            context, page = await driver.create_role_context(role, load_existing_state=False)
            start = cfg.target_url
            await driver.navigate_safely(page, start)
            console.print(Panel.fit(
                f"Trình duyệt đã mở cho role [bold]{role.label}[/bold].\n"
                "1. Đăng nhập như bình thường (SSO, MFA, captcha...)\n"
                "2. Đợi tới khi vào được trang chính của ứng dụng\n"
                "3. Quay lại đây và bấm [bold]Enter[/bold] (đừng đóng trình duyệt trước)",
                title="Đăng nhập thủ công", border_style="magenta"))
            if wait is not None:
                await asyncio.to_thread(wait)
            else:
                await asyncio.to_thread(input, "Đăng nhập xong thì bấm Enter... ")
            await driver.save_storage_state(context, role)
            await context.close()
            return Path(role.storage_state_path or "").exists()
        finally:
            await driver.close()

    ok = asyncio.run(_run())
    if ok:
        console.print(f"[green]✓ Đã lưu phiên vào {role.storage_state_path}[/green] "
                      "(file chứa cookie đăng nhập — không commit, không gửi cho người khác)")
    return ok


def check_weaver_live(server_url: str) -> bool:
    import httpx

    try:
        return httpx.get(server_url.rstrip("/") + "/health", timeout=3.0, verify=False).status_code < 500
    except httpx.HTTPError:
        return False
