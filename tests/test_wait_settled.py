"""Event-driven wait: returns fast on quiet pages and is not held hostage by polling or a hanging request."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mythcrawl.browser.driver import BrowserDriver
from mythcrawl.config import CrawlerConfig, RoleConfig
from mythcrawl.logging_utils import JsonlLogger

PAGE = b"""<html><body><div id=out>0</div><script>
let n = 0;
setInterval(() => fetch('/poll').then(() => {}), 300);          // background polling
fetch('/hang');                                                // long-poll that never answers in time
document.getElementById('b').onclick = () =>
  fetch('/slow').then(r => r.text()).then(t => { document.getElementById('out').textContent = t; });
</script><button id=b>go</button></body></html>""".replace(b"document.getElementById('b').onclick", b"window.go")


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        return

    def do_GET(self):
        if self.path == "/hang":
            time.sleep(8)
        if self.path == "/slow":
            time.sleep(0.4)
        body = PAGE if self.path == "/" else b"done"
        self.send_response(200)
        self.send_header("Content-Type", "text/html" if self.path == "/" else "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass


@pytest.mark.asyncio
async def test_wait_settled_is_event_driven(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    cfg = CrawlerConfig.model_validate({"target_url": url, "roles": [{"label": "guest", "privilege_rank": 0}]})
    driver = BrowserDriver(cfg, JsonlLogger(tmp_path / "t.jsonl"))
    await driver.start()
    try:
        ctx, page = await driver.create_role_context(RoleConfig(label="guest", privilege_rank=0), load_existing_state=False)
        await page.goto(url)
        t = time.monotonic()
        await driver.wait_settled(page, settle_ms=500)
        # polling + a hanging request: the old networkidle wait always ran to its 3 s ceiling here
        assert time.monotonic() - t < 1.6
        # an action whose response changes the DOM after 400 ms must be waited for
        await page.evaluate("window.go()")
        await driver.wait_settled(page, settle_ms=500)
        assert await page.inner_text("#out") == "done"
        await ctx.close()
    finally:
        await driver.close()
        srv.shutdown()
