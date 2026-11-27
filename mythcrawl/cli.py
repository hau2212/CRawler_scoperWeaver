"""MythCrawl CLI entrypoint (`scan`, `inspect-dom`, `auth`, `export`)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import List, Optional

import typer
from rich.console import Console
from rich.table import Table

from mythcrawl.analysis.normalizer import merge_role_requests
from mythcrawl.analysis.reconciler import reconcile_multi_role_runs, save_reconciliation_artifacts
from mythcrawl.browser.driver import BrowserDriver
from mythcrawl.config import CrawlerConfig, RoleConfig, load_config
from mythcrawl.engine.state_manager import build_human_action_name
from mythcrawl.engine.traversal import TraversalEngine
from mythcrawl.logging_utils import JsonlLogger
from mythcrawl.models import CapturedRequest, ElementInfo, ReconciliationReport, RoleRun
from mythcrawl.network.capture import NetworkCaptureManager
from mythcrawl.network.static_js import StaticJsScanner
from mythcrawl.output.excel_builder import build_excel_report
from mythcrawl.weaver.bridge import WeaverBridge, load_saved_credentials, save_saved_credentials

app = typer.Typer(
    name="mythcrawl",
    help="Deterministic-first Hybrid Multi-Role Web API Crawler CLI with Human UI Action Trails.",
    add_completion=False,
)
console = Console()


async def run_full_scan(config: CrawlerConfig, no_llm: bool = False) -> tuple[ReconciliationReport, Path, Optional[str]]:
    out_dir = Path(config.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    logger = JsonlLogger(out_dir / "telemetry.jsonl")
    weaver = WeaverBridge(config.weaver, logger=logger, force_no_llm=no_llm)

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
                run_rec = await engine.run(context, page)
                merged_eps = merge_role_requests(capture.records, role_label=role.label)

                if static_scanner and config.enable_static_js_scan:
                    live_keys = {e.endpoint_key for e in merged_eps}
                    ghosts = static_scanner.build_ghost_records(live_keys, role_label=role.label)
                    run_rec.ghost_endpoints_count = len(ghosts)
                    merged_eps.extend(ghosts)

                run_rec.endpoints = merged_eps
                role_runs.append(run_rec)
                all_raw_requests.extend(capture.records)

                console.print(
                    f"   [green]Done[/green] states={run_rec.states_visited}, actions={run_rec.actions_executed}, "
                    f"endpoints={len(merged_eps)}, raw_reqs={len(capture.records)}, stop={run_rec.stop_reason}"
                )
            finally:
                await context.close()
    finally:
        await driver.close()

    report = reconcile_multi_role_runs(config.target_url, role_runs)
    save_reconciliation_artifacts(report, out_dir)
    excel_path = build_excel_report(report, all_raw_requests, out_dir / "mythcrawl_report.xlsx")
    dashboard_url = await weaver.sync_report(report)
    return report, excel_path, dashboard_url


@app.command("scan")
def scan_cmd(
    config: Path = typer.Option(..., "--config", "-c", help="Path to config.yaml"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate config and print ordered roles without crawling"),
    no_llm: bool = typer.Option(False, "--no-llm", help="Run 100% deterministic mode (never call LLM/ScopeWeaver)"),
    screenshots: bool = typer.Option(False, "--screenshots", help="Capture spotlight screenshots for Excel rows"),
    weaver_url: Optional[str] = typer.Option(None, "--weaver-url", help="Override ScopeWeaver / AI Gateway URL"),
    api_key: Optional[str] = typer.Option(None, "--api-key", help="Override API key for ScopeWeaver / AI Gateway"),
    sync: bool = typer.Option(False, "--sync", help="Push finished crawl report to ScopeWeaver central GUI"),
) -> None:
    """Run deterministic-first multi-role web API crawl and build the 6-sheet Excel report."""
    cfg = load_config(config)
    if screenshots:
        cfg.capture_screenshots = True
    if weaver_url:
        cfg.weaver.server_url = weaver_url
        cfg.weaver.enabled = not no_llm
    if api_key:
        cfg.weaver.api_key = api_key
    if sync:
        cfg.weaver.sync_on_finish = True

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
    console.print(f"Master endpoints : {len(report.master_catalog)}")
    console.print(f"BFLA candidates  : {len(report.bfla_candidates)}")
    console.print(f"BOLA candidates  : {len(report.bola_candidates)}")
    console.print(f"Excel report     : [bold]{excel_path.resolve()}[/bold]")
    if dashboard_url:
        console.print(f"ScopeWeaver GUI  : [underline blue]{dashboard_url}[/underline blue]")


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
