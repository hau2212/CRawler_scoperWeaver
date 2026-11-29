"""MythCrawl CLI entrypoint (`scan`, `inspect-dom`, `auth`, `export`)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import List, Optional

import typer
from rich.console import Console
from rich.table import Table

from mythcrawl.analysis.coverage import build_role_coverage
from mythcrawl.analysis.tag_audit import audit_tags
from mythcrawl.analysis.normalizer import merge_role_requests
from mythcrawl.analysis.reconciler import reconcile_multi_role_runs, save_reconciliation_artifacts
from mythcrawl.browser.driver import BrowserDriver
from mythcrawl.config import BudgetConfig, CrawlerConfig, RoleConfig, WriteMode, load_config
from mythcrawl.engine.state_manager import build_human_action_name
from mythcrawl.engine.traversal import TraversalEngine
from mythcrawl.logging_utils import JsonlLogger
from mythcrawl.models import CapturedRequest, ElementInfo, ReconciliationReport, RoleRun, UncoveredItem
from mythcrawl.network.capture import NetworkCaptureManager
from mythcrawl.network.static_js import StaticJsScanner
from mythcrawl.output.excel_builder import build_excel_report
from mythcrawl.weaver.bridge import WeaverBridge, load_saved_credentials, save_saved_credentials

app = typer.Typer(
    name="mythcrawl",
    help=(
        "MythCrawl — crawl API theo role cho pre-assessment (thuật toán trước, Weaver AI sau, mọi request gắn tag).\n\n"
        "Gõ `mythcrawl` (không tham số) để mở menu interactive; `mythcrawl guide` để xem hướng dẫn."
    ),
    add_completion=False,
    invoke_without_command=True,
)
console = Console()


@app.callback()
def _main(ctx: typer.Context) -> None:
    """Bare `mythcrawl` opens the interactive menu."""
    if ctx.invoked_subcommand is None:
        _run_menu()


def _ask_existing_file(prompt: str, default: str = "config.yaml") -> Path:
    from rich.prompt import Prompt

    while True:
        p = Path(Prompt.ask(prompt, default=default))
        if p.exists():
            return p
        console.print(f"[red]Không thấy file {p}.[/red] Tạo mới bằng mục 1 (Tạo cấu hình mới).")


def _scan_file(path: Path, no_llm: bool, burp: Optional[str] = None) -> None:
    try:
        cfg = load_config(path)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        return
    if burp:
        cfg.upstream_proxy = burp
    from mythcrawl.wizard import print_config_summary

    print_config_summary(cfg)
    report, excel_path, _ = asyncio.run(run_full_scan(cfg, no_llm=no_llm or not cfg.weaver.enabled))
    console.print("\n[bold green]Crawl xong![/bold green]")
    print_run_summary(report, excel_path)


def _run_menu() -> None:
    from rich.prompt import Confirm, Prompt

    from mythcrawl.guide import interactive_menu, print_guide

    def new_cfg() -> None:
        init_cmd(output=Path(Prompt.ask("Lưu vào file", default="config.yaml")), from_file=None, run=None, check=True)

    def edit_cfg() -> None:
        p = _ask_existing_file("File config cần sửa")
        init_cmd(output=p, from_file=p, run=None, check=True)

    def run_cfg() -> None:
        p = _ask_existing_file("File config")
        use_ai = Confirm.ask("Dùng Weaver (AI) cho pha 2 (nếu file đã bật Weaver)?", default=True)
        burp = Prompt.ask("Proxy Burp (Enter = theo file)", default="") or None
        _scan_file(p, no_llm=not use_ai, burp=burp)

    def manual() -> None:
        p = _ask_existing_file("File config")
        cfg = load_config(p)
        labels = [r.label for r in cfg.ordered_roles()]
        login_cmd(config=p, role=Prompt.ask("Role", choices=labels, default=labels[0]))

    def check() -> None:
        from mythcrawl.wizard import check_logins_live

        cfg = load_config(_ask_existing_file("File config"))
        for lbl, (ok, msg) in check_logins_live(cfg).items():
            console.print(f"  {'[green]✓' if ok else '[red]✗'} {lbl}[/]: {msg}")

    def demo() -> None:
        mode = Prompt.ask("Weaver cho demo", choices=["mock", "off"], default="mock")
        demo_cmd(weaver=mode, weaver_key="", burp=Prompt.ask("Proxy Burp (Enter = không)", default="") or None,
                 headed=Confirm.ask("Hiện trình duyệt?", default=False), out=Path("./output/demo"))

    def mock() -> None:
        weaver_mock_cmd(port=int(Prompt.ask("Cổng", default="8088")), host="127.0.0.1")

    def guide() -> None:
        print_guide()

    interactive_menu({
        "1": ("Tạo cấu hình mới (từng bước) và chạy", new_cfg),
        "2": ("Sửa cấu hình có sẵn", edit_cfg),
        "3": ("Chạy crawl từ file config", run_cfg),
        "4": ("Đăng nhập thủ công cho 1 role (SSO / MFA)", manual),
        "5": ("Kiểm tra đăng nhập / phiên của các role", check),
        "6": ("Chạy demo trên app lab có sẵn", demo),
        "7": ("Bật Weaver mock (demo pha AI, không cần LLM key)", mock),
        "8": ("Hướng dẫn sử dụng", guide),
    })


async def run_full_scan(config: CrawlerConfig, no_llm: bool = False) -> tuple[ReconciliationReport, Path, Optional[str]]:
    out_dir = Path(config.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    logger = JsonlLogger(out_dir / "telemetry.jsonl")
    weaver = WeaverBridge(config.weaver, logger=logger, force_no_llm=no_llm)
    if config.weaver.enabled and not no_llm:
        ok = await weaver.check_health()
        console.print(
            f"[bold]Weaver (AI):[/bold] {weaver.server_url} -> "
            + ("[green]kết nối được[/green]" if ok else "[yellow]không kết nối được, sẽ chỉ chạy thuật toán[/yellow]")
        )
    # Algorithm first: Weaver stays silent until phase 2 (weaver.phase == "after")
    weaver.paused = config.weaver.phase == "after"

    driver = BrowserDriver(config, logger)
    await driver.start()

    role_runs: List[RoleRun] = []
    all_raw_requests: List[CapturedRequest] = []

    try:
        for role in config.ordered_roles():
            console.print(
                f"[bold cyan]>> Running role:[/bold cyan] [bold]{role.label}[/bold] "
                f"(privilege_rank={role.privilege_rank}, write_mode={config.write_mode.value})"
            )
            static_scanner = StaticJsScanner(config) if config.enable_static_js_scan else None
            capture = NetworkCaptureManager(
                config=config,
                role_label=role.label,
                logger=logger,
                output_jsonl=out_dir / f"api_capture_{role.label}.jsonl",
                static_js_scanner=static_scanner,
                tag_headers=config.tag_headers_for_role(role),
                auth_headers=role.extra_headers,
            )
            context, page = await driver.create_role_context(role, load_existing_state=True)
            try:
                # Hook capture & safety route guard BEFORE login (Phase A5 + A6)
                await capture.attach(context, page)
                engine = TraversalEngine(
                    config=config,
                    role=role,
                    driver=driver,
                    capture=capture,
                    logger=logger,
                    weaver=weaver,
                    output_dir=out_dir,
                    static_js_scanner=static_scanner,
                )
                try:
                    run_rec = await engine.run(context, page)
                except (KeyboardInterrupt, asyncio.CancelledError):
                    console.print(f"   [yellow]Interrupted — saving partial results for role '{role.label}'...[/yellow]")
                    run_rec = RoleRun(
                        role_label=role.label,
                        privilege_rank=role.privilege_rank,
                        account_ref=role.account_ref,
                        stop_reason="interrupted_by_user",
                        states_visited=len(engine.state_mgr.visited),
                        actions_executed=engine.actions_executed,
                        raw_requests_count=len(capture.records),
                        live_ids=capture.get_live_ids(),
                    )
                merged_eps = merge_role_requests(capture.records, role_label=role.label)

                if static_scanner and config.enable_static_js_scan:
                    live_keys = {e.endpoint_key for e in merged_eps}
                    ghosts = static_scanner.build_ghost_records(live_keys, role_label=role.label)
                    run_rec.ghost_endpoints_count = len(ghosts)
                    merged_eps.extend(ghosts)
                else:
                    ghosts = []

                run_rec.coverage = build_role_coverage(
                    role_label=role.label,
                    live_endpoints=merged_eps,
                    ghost_endpoints=ghosts,
                    scanner=static_scanner,
                    rounds=engine.coverage_rounds,
                    visited_url_norms=engine.visited_url_norms(),
                    stop_reason=engine.coverage_stop_reason or run_rec.stop_reason,
                    probe_enabled=config.coverage.probe_ghost_get,
                    probed_keys=engine._probed_keys,
                    weaver_summary=engine.weaver_summary,
                    weaver_flagged=[
                        UncoveredItem(endpoint_key=f"{st.url_norm} :: {label}", source="phase1", reason=reason)
                        for (st, label, reason) in engine.ai_targets.values()
                    ],
                )
                weaver.paused = config.weaver.phase == "after"

                run_rec.endpoints = merged_eps
                role_runs.append(run_rec)
                all_raw_requests.extend(capture.records)

                cov = run_rec.coverage
                console.print(
                    f"   [green]Done[/green] states={run_rec.states_visited}, actions={run_rec.actions_executed}, "
                    f"endpoints={len(merged_eps)}, raw_reqs={len(capture.records)}, stop={run_rec.stop_reason}"
                )
                console.print(
                    f"   Coverage: rounds={len(cov.rounds)}, map={cov.map_endpoints_reached}/{cov.map_endpoints} "
                    f"({cov.map_coverage_pct}%), routes={cov.routes_visited}/{cov.routes_discovered}, "
                    f"stop={cov.stop_reason}"
                )
                console.print(
                    f"   Weaver (AI): {cov.weaver_status} | chỗ cần AI={cov.weaver_targets}, "
                    f"API mới nhờ AI={cov.weaver_new_endpoints}, lượt gọi LLM={cov.weaver_llm_calls}"
                )
            finally:
                await context.close()
    finally:
        await driver.close()

    report = reconcile_multi_role_runs(config.target_url, role_runs)
    report.tag_audit = audit_tags(config, all_raw_requests)
    ta = report.tag_audit
    color = "green" if ta.passed else "red"
    console.print(
        f"[bold {color}]Tag audit:[/bold {color}] in_scope={ta.total_in_scope}, ok={ta.tagged_ok}, "
        f"missing={ta.missing_tag}, wrong={ta.wrong_tag}, session_mixups={ta.session_mixups} -> "
        f"{'PASS' if ta.passed else 'FAIL'}"
    )
    save_reconciliation_artifacts(report, out_dir)
    excel_path = build_excel_report(report, all_raw_requests, out_dir / "mythcrawl_report.xlsx")
    dashboard_url = await weaver.sync_report(report)
    return report, excel_path, dashboard_url


def print_run_summary(report: ReconciliationReport, excel_path: Path) -> None:
    """Final, demo-friendly summary: per-role coverage split by phase (algorithm vs Weaver) + tag audit."""
    tbl = Table(title="Kết quả theo role")
    for col in ("Role", "API live", "Bản đồ đã phủ", "Route", "Các vòng (API mới)", "Weaver (AI)"):
        tbl.add_column(col)
    for run in report.role_runs:
        c = run.coverage
        if c is None:
            continue
        rounds = ", ".join(f"v{r.round_index}:+{r.new_endpoints}" for r in c.rounds)
        ai = f"{c.weaver_status}" + (f" → +{c.weaver_new_endpoints} API" if c.weaver_status == "đã chạy" else "")
        tbl.add_row(run.role_label, str(c.live_endpoints),
                    f"{c.map_endpoints_reached}/{c.map_endpoints} ({c.map_coverage_pct}%)",
                    f"{c.routes_visited}/{c.routes_discovered}", rounds, ai)
    console.print(tbl)
    by_phase: dict[str, int] = {}
    for ep in report.master_catalog:
        k = {"algorithm": "Thuật toán", "weaver": "Weaver (AI)"}.get(ep.found_in_phase, "Chỉ có trong bản đồ")
        by_phase[k] = by_phase.get(k, 0) + 1
    console.print("API theo nguồn: " + ", ".join(f"{k}={v}" for k, v in by_phase.items()))
    ta = report.tag_audit
    if ta is not None:
        console.print(
            f"Tag audit: [{'green' if ta.passed else 'red'}]{'PASS' if ta.passed else 'FAIL'}[/] "
            f"({ta.tagged_ok}/{ta.total_in_scope} request đúng tag)"
        )
    console.print(f"Excel: [cyan]{Path(excel_path).resolve()}[/cyan]")


def _parse_headers(header_list: List[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for item in header_list:
        if ":" in item:
            k, v = item.split(":", 1)
            if k.strip():
                parsed[k.strip()] = v.strip()
    return parsed


def _parse_cookies(cookie_list: List[str]) -> List[dict[str, str]]:
    parsed: List[dict[str, str]] = []
    for item in cookie_list:
        for chunk in item.split(";"):
            if "=" in chunk:
                k, v = chunk.split("=", 1)
                if k.strip():
                    parsed.append({"name": k.strip(), "value": v.strip()})
    return parsed


@app.command("scan")
def scan_cmd(
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Target URL for quick 1-line CLI scan (no YAML needed)"),
    config: Optional[Path] = typer.Option(None, "--config", "-c", help="Path to multi-role config.yaml"),
    out: Optional[Path] = typer.Option(None, "--out", "-o", help="Output directory for Excel & JSON reports"),
    write_mode: Optional[WriteMode] = typer.Option(None, "--write-mode", help="capture_only | read_only | active"),
    headed: bool = typer.Option(False, "--headed", help="Show browser window while crawling"),
    max_time: Optional[int] = typer.Option(None, "--max-time", help="Max time budget in seconds per role"),
    header: List[str] = typer.Option([], "--header", "-H", help='Extra header (repeatable), e.g. -H "Authorization: Bearer ..."'),
    cookie: List[str] = typer.Option([], "--cookie", help='Cookie (repeatable), e.g. --cookie "session=abc"'),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate config and print ordered roles without crawling"),
    no_llm: bool = typer.Option(False, "--no-llm", help="Run 100% deterministic mode (never call LLM/ScopeWeaver)"),
    screenshots: bool = typer.Option(False, "--screenshots", help="Capture spotlight screenshots for Excel rows"),
    weaver_url: Optional[str] = typer.Option(None, "--weaver-url", help="Override ScopeWeaver / AI Gateway URL"),
    api_key: Optional[str] = typer.Option(None, "--api-key", help="Override API key for ScopeWeaver / AI Gateway"),
    sync: bool = typer.Option(False, "--sync", help="Push finished crawl report to ScopeWeaver central GUI"),
    burp: Optional[str] = typer.Option(None, "--burp", help="Upstream proxy for every role, e.g. http://127.0.0.1:8080"),
    probe_ghosts: bool = typer.Option(False, "--probe-ghosts", help="Coverage loop: directly GET endpoints only seen in JS/OpenAPI"),
    rounds: Optional[int] = typer.Option(None, "--rounds", help="Max coverage rounds per role (default 4)"),
) -> None:
    """Chạy crawl từ file config hoặc 1 URL (thuật toán trước, Weaver sau) và xuất Excel 8 sheet.

    Quick 1-line usage:
      mythcrawl scan -u https://example.com --no-llm --screenshots

    Multi-role YAML usage:
      mythcrawl scan -c config.yaml --no-llm
    """
    if config is not None:
        try:
            # --dry-run only validates structure, so missing ${MC_PASS_...} env vars are not an error there
            cfg = load_config(config, expand_env=not dry_run)
        except ValueError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=2)
        if url:
            cfg.target_url = url
    elif url:
        extra_headers = _parse_headers(header)
        cookies = _parse_cookies(cookie)
        cfg = CrawlerConfig(
            target_url=url,
            write_mode=write_mode or WriteMode.CAPTURE_ONLY,
            output_dir=str(out or Path("./output")),
            headless=not headed,
            capture_screenshots=screenshots,
            roles=[
                RoleConfig(
                    label="user" if (extra_headers or cookies) else "guest",
                    privilege_rank=0,
                    extra_headers=extra_headers,
                    cookies=cookies,
                )
            ],
            budget=BudgetConfig(max_time_seconds=max_time or 120),
        )
    else:
        console.print(
            "[red]Vui lòng truyền `--url <URL>` (quét nhanh 1 dòng) hoặc `--config <config.yaml>` (quét đa role).[/red]\n"
            "Chưa có file config? Chạy [cyan]mythcrawl init[/cyan] để cấu hình từng bước."
        )
        raise typer.Exit(code=2)

    if out is not None:
        cfg.output_dir = str(out)
    if write_mode is not None:
        cfg.write_mode = write_mode
    if headed:
        cfg.headless = False
    if max_time is not None:
        cfg.budget.max_time_seconds = max_time
    if screenshots:
        cfg.capture_screenshots = True
    if header and config is not None:
        parsed_h = _parse_headers(header)
        for r in cfg.roles:
            r.extra_headers.update(parsed_h)
    if cookie and config is not None:
        parsed_c = _parse_cookies(cookie)
        for r in cfg.roles:
            r.cookies.extend(parsed_c)
    if weaver_url:
        cfg.weaver.server_url = weaver_url
        cfg.weaver.enabled = not no_llm
    if api_key:
        cfg.weaver.api_key = api_key
    if sync:
        cfg.weaver.sync_on_finish = True
    if burp:
        cfg.upstream_proxy = burp
    if probe_ghosts:
        cfg.coverage.probe_ghost_get = True
    if rounds is not None:
        cfg.coverage.max_rounds = rounds

    if dry_run:
        console.print("[bold green]Config valid![/bold green]")
        console.print(f"Target URL : {cfg.target_url}")
        console.print(f"Scope Hosts: {', '.join(cfg.scope_hosts)}")
        console.print(f"Write Mode : {cfg.write_mode.value}")
        console.print(f"LLM Mode   : {'DISABLED (--no-llm)' if no_llm or not cfg.weaver.enabled else cfg.weaver.server_url}")
        tbl = Table(title="Roles (Ordered by privilege_rank: 0 = highest)")
        tbl.add_column("Order")
        tbl.add_column("Role Label")
        tbl.add_column("Privilege Rank")
        tbl.add_column("Account Ref")
        tbl.add_column("Storage State")
        for idx, r in enumerate(cfg.ordered_roles()):
            tbl.add_row(f"R{idx}", r.label, str(r.privilege_rank), r.account_ref or "-", r.storage_state_path or "-")
        console.print(tbl)
        return

    report, excel_path, dashboard_url = asyncio.run(run_full_scan(cfg, no_llm=no_llm))
    console.print("\n[bold green]Crawl finished successfully![/bold green]")
    print_run_summary(report, excel_path)
    console.print(f"Master endpoints : {len(report.master_catalog)}")
    console.print(f"BFLA candidates  : {len(report.bfla_candidates)}")
    console.print(f"BOLA candidates  : {len(report.bola_candidates)}")
    console.print(f"Excel report     : [bold]{excel_path.resolve()}[/bold]")
    if dashboard_url:
        console.print(f"ScopeWeaver GUI  : [underline blue]{dashboard_url}[/underline blue]")


@app.command("init")
def init_cmd(
    output: Path = typer.Option(Path("config.yaml"), "--output", "-o", help="File YAML sẽ lưu"),
    from_file: Optional[Path] = typer.Option(None, "--from", help="Mở file config có sẵn để sửa (giá trị cũ làm mặc định)"),
    run: Optional[bool] = typer.Option(None, "--run/--no-run", help="Chạy crawl ngay sau khi lưu (mặc định: hỏi)"),
    check: bool = typer.Option(True, "--check/--no-check", help="Cho phép thử đăng nhập & kết nối Weaver trong wizard"),
) -> None:
    """Cấu hình từng bước (domain → role/tài khoản → tag → Burp → độ phủ → Weaver AI → ngân sách), lưu YAML và chạy.

      mythcrawl init                      # tạo mới config.yaml
      mythcrawl init --from config.yaml   # sửa file có sẵn
    """
    from mythcrawl.wizard import (
        Asker, check_logins_live, check_weaver_live, manual_login_live, run_wizard, save_config_yaml,
    )

    base = load_config(from_file, expand_env=False) if from_file else None
    if base is None and output.exists():
        if typer.confirm(f"{output} đã tồn tại. Mở nó để sửa (thay vì tạo mới)?", default=True):
            base = load_config(output, expand_env=False)
    file_cfg, runtime_cfg, env_vars = run_wizard(
        base=base,
        asker=Asker(),
        check_login=check_logins_live if check else None,
        check_weaver=check_weaver_live if check else None,
        manual_login=manual_login_live,
    )
    if not typer.confirm(f"Lưu cấu hình vào {output}?", default=True):
        console.print("[yellow]Không lưu.[/yellow]")
        raise typer.Exit(code=1)
    save_config_yaml(file_cfg, output, env_vars)
    console.print(f"[green]✓ Đã lưu {output}[/green]")
    if env_vars:
        console.print("Trước khi chạy lại từ file, đặt mật khẩu vào biến môi trường:")
        for name in env_vars:
            console.print(f"  [cyan]export {name}='...'[/cyan]")
    console.print(f"Chạy lại bất cứ lúc nào: [cyan]mythcrawl scan -c {output}[/cyan]")

    if run is None:
        run = typer.confirm("Chạy crawl ngay bây giờ?", default=True)
    if not run:
        return
    no_llm = not runtime_cfg.weaver.enabled
    report, excel_path, _ = asyncio.run(run_full_scan(runtime_cfg, no_llm=no_llm))
    console.print("\n[bold green]Crawl xong![/bold green]")
    print_run_summary(report, excel_path)


@app.command("login")
def login_cmd(
    config: Path = typer.Option(Path("config.yaml"), "--config", "-c", help="File config"),
    role: str = typer.Option(..., "--role", "-r", help="Tên role cần đăng nhập thủ công"),
) -> None:
    """Đăng nhập thủ công (SSO / MFA / captcha): mở trình duyệt, bạn tự đăng nhập, tool lưu phiên để crawl."""
    from mythcrawl.wizard import manual_login_live

    try:
        cfg = load_config(config)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2)
    if role not in {r.label for r in cfg.roles}:
        console.print(f"[red]Không có role '{role}'.[/red] Có: {', '.join(r.label for r in cfg.roles)}")
        raise typer.Exit(code=2)
    if not manual_login_live(cfg, role):
        raise typer.Exit(code=1)


@app.command("guide")
def guide_cmd(
    section: Optional[str] = typer.Argument(None, help="Chỉ xem 1 mục, vd: xác thực, tag, weaver, lệnh"),
    export: Optional[Path] = typer.Option(None, "--export", help="Ghi hướng dẫn ra file Markdown"),
) -> None:
    """Hướng dẫn sử dụng ngay trong terminal."""
    from mythcrawl.guide import export_guide, print_guide

    if export:
        export_guide(export)
        console.print(f"[green]✓ Đã ghi {export}[/green]")
        return
    print_guide(section)


@app.command("demo")
def demo_cmd(
    weaver: str = typer.Option("mock", "--weaver", help="mock (mặc định) | off | URL Weaver gateway thật"),
    weaver_key: str = typer.Option("", "--weaver-key", help="API key khi dùng gateway thật"),
    burp: Optional[str] = typer.Option(None, "--burp", help="Đẩy traffic demo qua Burp, vd http://127.0.0.1:8080"),
    headed: bool = typer.Option(False, "--headed", help="Hiện trình duyệt để xem tool thao tác"),
    out: Path = typer.Option(Path("./output/demo"), "--out"),
) -> None:
    """Demo trọn quy trình trên app lab có sẵn (2 role, form khó cho Weaver, route ẩn) — không cần target thật."""
    import sys

    from mythcrawl.lab import demo as lab_demo

    argv = ["mythcrawl-demo", "--weaver", weaver, "--out", str(out)]
    if weaver_key:
        argv += ["--weaver-key", weaver_key]
    if burp:
        argv += ["--burp", burp]
    if headed:
        argv.append("--headed")
    saved, sys.argv = sys.argv, argv
    try:
        lab_demo.main()
    finally:
        sys.argv = saved


@app.command("setup")
def setup_cmd(
    check_only: bool = typer.Option(False, "--check", help="Chỉ kiểm tra, không tải trình duyệt"),
    with_deps: bool = typer.Option(False, "--with-deps", help="Linux: cài thêm thư viện hệ thống (cần sudo)"),
) -> None:
    """Cài Chromium cho Playwright ngay trong môi trường của mythcrawl (dùng được khi cài bằng pipx) và kiểm tra."""
    import subprocess
    import sys

    if not check_only:
        cmd = [sys.executable, "-m", "playwright", "install", "chromium"] + (["--with-deps"] if with_deps else [])
        console.print(f"[bold]Đang cài trình duyệt:[/bold] {' '.join(cmd[2:])}")
        if subprocess.run(cmd).returncode != 0:
            console.print("[red]Cài trình duyệt thất bại.[/red] Trên Linux thử: [cyan]mythcrawl setup --with-deps[/cyan]")
            raise typer.Exit(code=1)

    async def _probe() -> str:
        cfg = CrawlerConfig(target_url="http://127.0.0.1", roles=[RoleConfig(label="probe", privilege_rank=0)],
                            output_dir=str(Path.home() / ".mythcrawl"))
        driver = BrowserDriver(cfg, JsonlLogger(Path.home() / ".mythcrawl" / "setup_check.jsonl"))
        await driver.start()
        version = driver._browser.version if driver._browser else "?"
        await driver.close()
        return version

    try:
        version = asyncio.run(_probe())
        console.print(f"[green]✓ Mở được trình duyệt[/green] (Chromium {version}). Sẵn sàng: chạy [cyan]mythcrawl[/cyan]")
    except Exception as exc:
        console.print(f"[red]✗ Chưa mở được trình duyệt:[/red] {str(exc).splitlines()[0][:200]}")
        console.print("Chạy [cyan]mythcrawl setup[/cyan] (bỏ --check) để tải Chromium.")
        raise typer.Exit(code=1)


@app.command("weaver-serve")
def weaver_serve_cmd(
    port: int = typer.Option(8088, "--port", "-p"),
    host: str = typer.Option("127.0.0.1", "--host", help="0.0.0.0 để cả team dùng chung"),
    api_keys: str = typer.Option(..., "--api-keys", help="Key cho phép tool gọi gateway, nhiều key cách nhau dấu phẩy"),
    llm_base_url: str = typer.Option("https://api.openai.com/v1", "--llm-base-url",
                                     help="API kiểu OpenAI: OpenAI, GLM, Ollama (http://127.0.0.1:11434/v1), vLLM..."),
    llm_model: str = typer.Option("gpt-4o-mini", "--llm-model"),
    data_dir: Path = typer.Option(Path.home() / ".mythcrawl" / "gateway", "--data-dir"),
) -> None:
    """Chạy Weaver gateway THẬT (gọi LLM). LLM key đọc từ biến môi trường LLM_API_KEY (hoặc hỏi ẩn khi chạy).

    Cần gói gateway:  pipx inject mythcrawl fastapi uvicorn
    """
    import os

    try:
        import fastapi  # noqa: F401
        import uvicorn
    except ImportError:
        console.print("[red]Thiếu fastapi/uvicorn.[/red] Cài: [cyan]pipx inject mythcrawl fastapi uvicorn[/cyan]")
        raise typer.Exit(code=1)
    llm_key = os.environ.get("LLM_API_KEY", "")
    if not llm_key and "127.0.0.1:11434" not in llm_base_url and "localhost:11434" not in llm_base_url:
        llm_key = typer.prompt("LLM_API_KEY (nhập ẩn)", hide_input=True, default="", show_default=False)
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ.update({
        "GATEWAY_API_KEYS": api_keys,
        "LLM_BASE_URL": llm_base_url,
        "LLM_MODEL": llm_model,
        "LLM_API_KEY": llm_key or "local",
        "GATEWAY_CACHE_FILE": str(data_dir / "shared_llm_cache.json"),
    })
    from weaver_gateway.app import app as gateway_app

    console.print(f"[bold magenta]Weaver gateway[/bold magenta] tại http://{host}:{port} → LLM {llm_base_url} ({llm_model})")
    console.print(f"Trong config: weaver.server_url = http://{host if host != '0.0.0.0' else '<IP máy này>'}:{port}, "
                  "weaver.api_key = một trong các --api-keys")
    uvicorn.run(gateway_app, host=host, port=port, log_level="warning")


@app.command("weaver-mock")
def weaver_mock_cmd(
    port: int = typer.Option(8088, "--port", "-p"),
    host: str = typer.Option("127.0.0.1", "--host"),
) -> None:
    """Chạy Weaver gateway giả lập (luật đơn giản, KHÔNG phải AI) để demo pha 2 khi chưa có LLM key."""
    import time

    from mythcrawl.weaver.mock_gateway import start_mock_gateway

    server, url, stats = start_mock_gateway(host=host, port=port)
    console.print(f"[bold magenta]Weaver mock[/bold magenta] đang chạy tại {url}  (Ctrl+C để dừng)")
    console.print(f"Dùng: weaver.server_url = {url} trong config, hoặc --weaver-url {url}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.shutdown()
        console.print(f"Đã dừng. Số lượt gọi: {stats}")


@app.command("inspect-dom")
def inspect_dom_cmd(
    url: str = typer.Option(..., "--url", "-u", help="Target URL to extract interactive elements in visual order"),
    headless: bool = typer.Option(True, "--headless/--headed", help="Run browser headless"),
) -> None:
    """Phase A2 deliverable: dump visual-ordered interactive elements and human UI names for any URL."""

    async def _inspect() -> dict:
        cfg = CrawlerConfig(
            target_url=url,
            roles=[RoleConfig(label="inspect", privilege_rank=0)],
            headless=headless,
            output_dir="./output",
        )
        logger = JsonlLogger(Path(cfg.output_dir) / "inspect.jsonl")
        driver = BrowserDriver(cfg, logger)
        await driver.start()
        try:
            ctx, page = await driver.create_role_context(cfg.roles[0], load_existing_state=False)
            await driver.navigate_safely(page, url)
            dom = await driver.extract_dom_state(page)
            await ctx.close()
            return dom
        finally:
            await driver.close()

    dom = asyncio.run(_inspect())
    tbl = Table(title=f"Visual-Ordered Elements ({dom.get('page_title_label') or url})")
    tbl.add_column("#", justify="right")
    tbl.add_column("Sort (row,x)")
    tbl.add_column("Kind")
    tbl.add_column("Human UI Name")
    tbl.add_column("Signature")

    for idx, raw_el in enumerate(dom.get("elements", []), start=1):
        el = ElementInfo.model_validate(raw_el)
        human_name = build_human_action_name(dom["url"], dom.get("page_title_label", ""), [], el, is_page_load=False)
        tbl.add_row(str(idx), str(tuple(el.sort_key)), el.kind, human_name, el.signature[:60])
    console.print(tbl)


@app.command("auth")
def auth_cmd(
    server_url: str = typer.Option(..., "--server-url", prompt="ScopeWeaver / AI Gateway URL"),
    api_key: str = typer.Option(..., "--api-key", prompt="API Key", hide_input=True),
) -> None:
    """Save Central ScopeWeaver / AI Gateway credentials locally (~/.mythcrawl/credentials.yaml)."""
    path = save_saved_credentials(server_url, api_key)
    console.print(f"[green]Saved credentials to[/green] {path}")


@app.command("whoami")
def whoami_cmd() -> None:
    """Show configured central ScopeWeaver / AI Gateway connection."""
    creds = load_saved_credentials()
    if not creds:
        console.print("[yellow]No saved credentials found. Run `mythcrawl auth` first.[/yellow]")
        return
    masked = creds.get("api_key", "")
    masked = (masked[:6] + "..." + masked[-4:]) if len(masked) > 12 else ("***" if masked else "(empty)")
    console.print(f"Server URL: {creds.get('server_url', '')}")
    console.print(f"API Key   : {masked}")


@app.command("export")
def export_cmd(
    output_dir: Path = typer.Option(Path("./output"), "--output-dir", "-o", help="Directory containing JSON crawl artifacts"),
    excel_out: Optional[Path] = typer.Option(None, "--excel", "-e", help="Destination .xlsx path"),
) -> None:
    """Rebuild the 6-sheet Excel report from saved role_endpoints_*.json and api_capture_*.jsonl files."""
    role_runs: List[RoleRun] = []
    for p in sorted(output_dir.glob("role_endpoints_*.json")):
        role_runs.append(RoleRun.model_validate_json(p.read_text(encoding="utf-8")))
    if not role_runs:
        console.print(f"[red]No role_endpoints_*.json found in {output_dir}[/red]")
        raise typer.Exit(code=1)

    raw_requests: List[CapturedRequest] = []
    for p in sorted(output_dir.glob("api_capture_*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                raw_requests.append(CapturedRequest.model_validate_json(line))

    target_url = raw_requests[0].source_page_url if raw_requests else "http://localhost"
    report = reconcile_multi_role_runs(target_url, role_runs)
    dest = excel_out or (output_dir / "mythcrawl_report.xlsx")
    build_excel_report(report, raw_requests, dest)
    console.print(f"[green]Exported Excel report:[/green] {dest.resolve()}")
