#!/usr/bin/env python3
"""Local, disposable HTTP proxy-auth compatibility check. No real targets or credentials."""
import base64
import http.server
import json
import os
import pathlib
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from urllib.parse import urlsplit

TARGET = 'http://artex-proxy-test.invalid/check'

class Probe(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, *_):
        pass
    def do_CONNECT(self):
        self.send_error(403)
    def do_GET(self):
        # This is a synthetic proxy: never forwards or resolves any hostname.
        u = urlsplit(self.path)
        if u.scheme != 'http' or u.netloc != 'artex-proxy-test.invalid':
            self.send_error(403)
            return
        auth = self.headers.get_all('Proxy-Authorization', [])
        allowed = len(auth) == 1 and secrets.compare_digest(auth[0], self.server.expected)
        with self.server.lock:
            if u.path == '/check':
                self.server.counts['allow' if allowed else 'deny'] += 1
        self.send_response(200 if allowed else 407)
        if not allowed:
            self.send_header('Proxy-Authenticate', 'Basic realm="ARTEX local test"')
        body = b'<html><title>ARTEX proxy test</title><body>fixture</body></html>' if allowed else b'Proxy authentication required'
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True


def run(cmd, env, timeout=30):
    try:
        p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip()
    except subprocess.TimeoutExpired:
        return 124, ''


def main():
    if not shutil.which('playwright-cli') or not shutil.which('curl'):
        raise SystemExit('STOP: playwright-cli or curl missing')
    if os.geteuid() == 0:
        raise SystemExit('STOP: run as the ARTEX executor UID, not root')
    os.umask(0o077)
    env = {k:v for k,v in os.environ.items() if not (k.lower().endswith('_proxy') or k.startswith('PLAYWRIGHT_MCP_PROXY') or k in ('PLAYWRIGHT_MCP_CONFIG','PLAYWRIGHT_CLI_CONFIG','PLAYWRIGHT_CLI_SESSION'))}
    env['PLAYWRIGHT_MCP_BROWSER'] = 'chromium'
    servers = []
    threads = []
    name = 'artex-auth-smoke-' + uuid.uuid4().hex[:12]
    # Keep socket pathname short for Unix domain socket limits.
    with tempfile.TemporaryDirectory(prefix='artex-auth-', dir='/tmp') as tmp:
        env['TMPDIR'] = tmp
        try:
            for who in ('admin', 'alice'):
                s = http.server.ThreadingHTTPServer(('127.0.0.1',0), Probe)
                s.username = who
                s.password = secrets.token_hex(24)
                s.expected = 'Basic '+base64.b64encode((who+':'+s.password).encode()).decode()
                s.lock = threading.Lock()
                s.counts = {'allow':0,'deny':0}
                servers.append(s)
                t = threading.Thread(target=s.serve_forever, daemon=True)
                t.start(); threads.append(t)
            a,b = servers
            def curl(s, client, expected):
                cmd = ['curl','--silent','--max-time','5','--output','/dev/null','--write-out','%{http_code}','--noproxy','','--proxy',f'http://127.0.0.1:{s.server_port}']
                if client is not None:
                    cmd += ['--proxy-user',client.username+':'+client.password]
                rc,out=run(cmd+[TARGET],env,8)
                if rc != 0 or out != str(expected):
                    raise RuntimeError(f'curl fixture: expected {expected}, got rc={rc}, status={out!r}')
            curl(a,a,200); curl(b,b,200); curl(a,b,407); curl(b,a,407); curl(a,None,407)
            print('PASS: local fixture correct credentials accepted; wrong/missing credentials denied',flush=True)
            for i,s in enumerate(servers):
                session = name+'-'+str(i)
                cfg = pathlib.Path(tmp)/f'config-{i}.json'
                cfg.write_text(json.dumps({'browser':{'browserName':'chromium','launchOptions':{'headless':True,'proxy':{'server':f'http://127.0.0.1:{s.server_port}','username':s.username,'password':s.password,'bypass':'<-loopback>'}}}}))
                before = s.counts['allow']
                other=servers[1-i]
                other_before=other.counts['allow']
                try:
                    rc,_=run(['playwright-cli','-s='+session,'open',TARGET,'--config='+str(cfg)],env,45)
                    if rc != 0 or s.counts['allow'] <= before or other.counts['allow'] != other_before:
                        raise RuntimeError(f'Playwright fixture {i}: rc={rc}, authorized requests={s.counts["allow"]-before}, other proxy requests={other.counts["allow"]-other_before}; credentials/config compatibility not established')
                    print(f'PASS: browser {i+1} authenticates to its assigned mock proxy',flush=True)
                finally:
                    rc,_=run(['playwright-cli','-s='+session,'close'],env,15)
                    if rc != 0:
                        print(f'WARNING: could not confirm close of test session {session}; exit={rc}',flush=True)
            print('PASS: local Playwright proxy credential compatibility (not actual ARTEX isolation)',flush=True)
        finally:
            for s in servers:
                s.shutdown(); s.server_close()
            for t in threads:
                t.join(timeout=2)

if __name__=='__main__':
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit('FAIL: '+str(exc))
