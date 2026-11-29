"""Classic HTML-form login (POST navigation, 302 redirect) over HTTPS through the role port and an upstream
intercepting proxy (a second mitmproxy plays Burp) — the shape of ASP.NET portals like portal.*.edu.vn."""

from __future__ import annotations

import shutil
import ssl
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, List

import pytest

from mythcrawl.config import CrawlerConfig, LoginConfig, RoleConfig
from mythcrawl.serve.egress_runner import EgressRunner, wait_ports
from mythcrawl.serve.session import CrawlSession

LOGIN = b"""<html><body><form method="post"><div class="loginbox-textbox"><input type="text" name="txtTaiKhoan"></div>
<div class="loginbox-textbox"><input type="password" name="txtMatKhau" id="txtMatKhau"></div>
<div class="loginbox-submit"><input type="submit" value="Dang nhap" onclick="ValidateUser()"></div></form>
<script>function ValidateUser(){ return true; }</script></body></html>"""
SURVEY = b"""<html><body><form method="post"><h1>Khao sat hoc phi</h1></form></body></html>"""


def start_portal(tmp: Path):
    log: List[Any] = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            return

        def _send(self, code: int, body: bytes = b"", headers: dict | None = None) -> None:
            self.send_response(code)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            log.append(("GET", self.path, self.headers.get("X-Role-Tag")))
            if self.path.startswith("/KhaoSat"):
                ok = "auth=1" in (self.headers.get("Cookie") or "")
                return self._send(200, SURVEY, {"Content-Type": "text/html"}) if ok else self._send(302, b"", {"Location": "/Login"})
            return self._send(200, LOGIN, {"Content-Type": "text/html"})

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
            log.append(("POST", self.path, self.headers.get("X-Role-Tag"), body))
            f = urllib.parse.parse_qs(body)
            if f.get("txtTaiKhoan") == ["24-0-00627"] and f.get("txtMatKhau") == ["pw"]:
                return self._send(302, b"<html>Object moved</html>", {"Location": "/KhaoSat/HocPhi", "Set-Cookie": "auth=1; Path=/"})
            return self._send(200, LOGIN, {"Content-Type": "text/html"})

    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(tmp / "k.pem"), "-out",
                    str(tmp / "c.pem"), "-days", "1", "-subj", "/CN=localhost"], check=True, capture_output=True)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(tmp / "c.pem"), str(tmp / "k.pem"))
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, log, f"https://localhost:{srv.server_address[1]}"


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl needed for the HTTPS portal")
@pytest.mark.asyncio
@pytest.mark.parametrize("marker", ["#menu .navbar-right", None])
async def test_form_post_login_https_through_role_port_and_burp(tmp_path: Path, marker) -> None:
    portal, log, base = start_portal(tmp_path)
    burp_port = 19380 if marker else 19381
    burp = subprocess.Popen([sys.executable, "-c",
                             "import sys; from mitmproxy.tools.main import mitmdump; sys.exit(mitmdump(sys.argv[1:]))",
                             "--mode", f"regular@127.0.0.1:{burp_port}", "--set", "ssl_insecure=true",
                             "--set", f"confdir={tmp_path / 'burp'}", "-q"])
    try:
        assert wait_ports("127.0.0.1", [burp_port])
        login = LoginConfig(login_url=f"{base}/Login", username="24-0-00627", password="pw",
                            username_selector="input[name='txtTaiKhoan']", password_selector="#txtMatKhau",
                            submit_selector=".loginbox-submit input[type='submit']", wait_after_submit_ms=8000,
                            success_marker_selector=marker)
        cfg = CrawlerConfig(target_url=f"{base}/Login", roles=[RoleConfig(label="client", privilege_rank=0, login=login)])
        egress = EgressRunner(tmp_path / "egress", upstream=f"http://127.0.0.1:{burp_port}")
        session = CrawlSession(cfg, tmp_path / "work", egress=egress, port_base=19390 if marker else 19395)
        res = await session.start(fresh_login=True, restart=True)
        await session.stop()
        role = res["roles"][0]
        posts = [x for x in log if x[0] == "POST"]
        assert posts and posts[-1][2] == "client" and "txtMatKhau=pw" in posts[-1][3]   # body + tag reached server
        if marker:
            # the survey page after the redirect has no #menu → the marker never shows: must be reported clearly
            assert not role["authenticated"] and "#menu .navbar-right" in role["message"] and "302" in role["message"]
        else:
            # default URL check (/Login → /KhaoSat/HocPhi) recognises the login
            assert role["authenticated"], role
            assert ("GET", "/KhaoSat/HocPhi", "client") in log
    finally:
        burp.terminate()
        portal.shutdown()
