"""HTTP server for the crawl console (stdlib only besides mitmproxy for the proxies).

Security: binds 127.0.0.1 only and every /api call needs the operator token printed
at startup. Artex agents run in a container that can reach the host through
host.docker.internal, so the Host header is checked too: a request that does not
address 127.0.0.1/localhost is refused before the token is even looked at.
"""
import argparse
import hmac
import json
import re
import secrets
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .core import ArtexLink, Console, ConsoleError

STATIC = Path(__file__).resolve().parent / "static"
ROUTE = re.compile(r"^/api/(batches|sessions)(?:/([A-Za-z0-9_-]{1,128}))?(?:/([a-z]+))?$")


def make_handler(console, token, port):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "ArtexCrawlConsole/1.0"

        def log_message(self, fmt, *args):            # keep the terminal for the operator
            if self.path.startswith("/api/") and self.command != "GET":
                sys.stderr.write("[console] %s %s\n" % (self.command, self.path))

        # ---- helpers
        def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _guard(self):
            if self.headers.get("Host", "") not in allowed_hosts:
                self._send(403, {"error": "host not allowed"})
                return False
            return True

        def _authed(self):
            got = self.headers.get("X-Console-Token", "")
            if not hmac.compare_digest(got, token):
                self._send(401, {"error": "Thiếu hoặc sai token. Mở đúng đường link in ra trong terminal."})
                return False
            return True

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 64 * 1024:
                raise ConsoleError("Request quá lớn.")
            return json.loads(self.rfile.read(n) or b"{}")

        # ---- routes
        def do_GET(self):
            if not self._guard():
                return
            if self.path in ("/", "/index.html"):
                html = (STATIC / "index.html").read_bytes()
                return self._send(200, html, "text/html; charset=utf-8",
                                  {"Content-Security-Policy":
                                   "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                   "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                   "font-src https://fonts.gstatic.com; connect-src 'self'; "
                                   "frame-ancestors 'none'"})
            if not self.path.startswith("/api/"):
                return self._send(404, {"error": "not found"})
            if not self._authed():
                return
            try:
                if self.path == "/api/state":
                    return self._send(200, console.snapshot())
                m = ROUTE.match(self.path)
                if m and m.group(1) == "batches" and m.group(3) == "manifest":
                    data = json.dumps(console.manifest(m.group(2)), indent=2).encode()
                    return self._send(200, data, "application/json", {
                        "Content-Disposition": f'attachment; filename="sessions-{m.group(2)}.json"'})
                if m and m.group(1) == "sessions" and m.group(3) == "monitor":
                    return self._send(200, console.session_monitor(m.group(2)))
                return self._send(404, {"error": "not found"})
            except ConsoleError as e:
                return self._send(400, {"error": str(e)})

        def do_POST(self):
            if not self._guard() or not self._authed():
                return
            try:
                m = ROUTE.match(self.path)
                if self.path == "/api/batches":
                    return self._send(200, console.create_batch(self._body()))
                if m and m.group(1) == "batches" and m.group(2):
                    action = m.group(3)
                    if action == "register":
                        return self._send(200, {"results": console.register_batch(m.group(2))})
                    if action == "stop":
                        return self._send(200, console.stop_batch(m.group(2)))
                    if action == "delete":
                        console.delete_batch(m.group(2))
                        return self._send(200, {"ok": True})
                return self._send(404, {"error": "not found"})
            except ConsoleError as e:
                return self._send(400, {"error": str(e)})
            except (ValueError, OSError) as e:
                return self._send(400, {"error": f"{type(e).__name__}: {e}"})

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m console",
                                 description="ARTEX crawl console: tagging proxies + session registration")
    ap.add_argument("--port", type=int, default=8790, help="console UI port (127.0.0.1 only)")
    ap.add_argument("--upstream", default="http://127.0.0.1:8788",
                    help="Artex recording proxy the tagging proxies forward to")
    ap.add_argument("--artex-data", metavar="DIR",
                    help="write sessions into this Artex data dir instead of the Docker container "
                         "(original V6.2 Linux setup; run as root)")
    ap.add_argument("--service", default="artex", help="docker compose service name of Artex")
    args = ap.parse_args(argv)

    link = ArtexLink("dir", args.artex_data) if args.artex_data else ArtexLink("docker", service=args.service)
    console = Console(link, upstream=args.upstream)
    token = secrets.token_urlsafe(24)

    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(console, token, args.port))
    url = f"http://127.0.0.1:{args.port}/#token={token}"
    print("=" * 64)
    print(" ARTEX Crawl Console")
    print("=" * 64)
    print(f" Mở giao diện:  {url}")
    print(f" Artex:         {'thư mục ' + args.artex_data if args.artex_data else 'Docker (service ' + args.service + ')'}")
    print(f" Upstream:      {args.upstream}")
    print(" Ctrl+C để dừng console (mọi proxy do console bật cũng dừng theo).")
    print("=" * 64, flush=True)

    def shutdown(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, shutdown)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("\nĐang dừng các proxy...", flush=True)
        console.stop_all()
        httpd.server_close()


if __name__ == "__main__":
    main()
