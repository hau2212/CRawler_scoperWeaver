"""End-to-end demo on the bundled lab app: 2 roles, infrastructure tagging, coverage loop, Excel report.

    python -m mythcrawl.lab.demo
    python -m mythcrawl.lab.demo --burp http://127.0.0.1:8080 --probe-ghosts --headed
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from pathlib import Path

from rich.console import Console

from mythcrawl.cli import print_run_summary, run_full_scan
from mythcrawl.config import (
    BudgetConfig, CoverageConfig, CrawlerConfig, LoginConfig, RoleConfig, WeaverConfig, WriteMode,
)
from mythcrawl.lab.server import start_lab_server
from mythcrawl.weaver.mock_gateway import start_mock_gateway

console = Console()


def _login(base_url: str, email: str, password: str) -> LoginConfig:
    return LoginConfig(
        login_url=f"{base_url}/#/login",
        username_selector="#email",
        password_selector="#password",
        submit_selector="#loginButton",
        username=email,
        password=password,
        success_marker_selector="[data-testid='user-menu']",
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="MythCrawl demo trên app lab (admin + customer)")
    ap.add_argument("--burp", default=None, help="Upstream proxy, ví dụ http://127.0.0.1:8080")
    ap.add_argument("--probe-ghosts", action="store_true", help="Gọi thử GET chỉ có trong bản đồ JS")
    ap.add_argument("--weaver", default="mock",
                    help="Pha 2 AI: 'mock' (gateway giả lập, mặc định), 'off', hoặc URL Weaver gateway thật")
    ap.add_argument("--weaver-key", default="", help="API key cho Weaver gateway thật")
    ap.add_argument("--headed", action="store_true", help="Hiện cửa sổ trình duyệt")
    ap.add_argument("--out", default="./output/demo", help="Thư mục kết quả")
    args = ap.parse_args()

    server, lab_state, base_url = start_lab_server()
    console.print(f"[bold]App lab chạy tại[/bold] {base_url}  (admin@lab.local / customer@lab.local)")
    gw = None
    weaver = WeaverConfig(enabled=False)
    if args.weaver == "mock":
        gw, gw_url, _ = start_mock_gateway()
        weaver = WeaverConfig(enabled=True, server_url=gw_url, api_key="demo",
                              cache_path=str(Path(args.out) / "llm_cache.json"))
        console.print(f"[magenta]Weaver mock[/magenta] tại {gw_url} (luật đơn giản, không phải LLM thật)")
    elif args.weaver != "off":
        weaver = WeaverConfig(enabled=True, server_url=args.weaver, api_key=args.weaver_key,
                              cache_path=str(Path(args.out) / "llm_cache.json"))
    try:
        cfg = CrawlerConfig(
            target_url=base_url,
            write_mode=WriteMode.CAPTURE_ONLY,
            output_dir=args.out,
            headless=not args.headed,
            upstream_proxy=args.burp,
            coverage=CoverageConfig(max_rounds=4, probe_ghost_get=args.probe_ghosts),
            weaver=weaver,
            roles=[
                RoleConfig(label="admin", privilege_rank=0, login=_login(base_url, "admin@lab.local", "admin123")),
                RoleConfig(label="customer", privilege_rank=1,
                           login=_login(base_url, "customer@lab.local", "user123")),
            ],
            budget=BudgetConfig(max_time_seconds=90, max_states=40, max_actions=120, max_depth=4,
                                baseline_polling_seconds=1.5, action_settle_ms=300),
        )
        report, excel_path, _ = asyncio.run(run_full_scan(cfg, no_llm=not weaver.enabled))
        console.print()
        print_run_summary(report, excel_path)

        # Server-side proof: tags that actually arrived at the target match the logged-in session
        authed = [r for r in lab_state.seen_api_requests if r[2]]
        bad = [r for r in authed if r[3] != r[2]]
        per_role = Counter(r[3] for r in authed)
        console.print(
            f"[bold]Phía server[/bold] nhận {len(authed)} API request có phiên đăng nhập, theo tag: {dict(per_role)}; "
            f"tag lệch phiên: [{'green' if not bad else 'red'}]{len(bad)}[/]"
        )
    finally:
        server.shutdown()
        if gw is not None:
            gw.shutdown()


if __name__ == "__main__":
    main()
