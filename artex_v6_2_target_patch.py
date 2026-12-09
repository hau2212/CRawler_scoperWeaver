#!/usr/bin/env python3
"""V6.2 local HTTP lab origins. Run from ARTEX root. --check writes nothing."""
import argparse
import ast
from datetime import datetime
from pathlib import Path
import re
import shutil
import sys

TARGET_RE = r'http://host\.docker\.internal:(5000|51[0-9]{2})/?'
PY_VALIDATION = '''def valid_lab_target(value):
    # Explicit local lab origins only; exclude other services and HTTPS.
    return isinstance(value, str) and re.fullmatch(
        r"http://host\\.docker\\.internal:(5000|51[0-9]{2})/?", value
    ) is not None


'''

def edit(s, old, new, label):
    if s.count(old) != 1:
        raise ValueError(f'{label}: expected one anchor, found {s.count(old)}: {old[:100]!r}')
    return s.replace(old, new, 1)

def binding(s):
    s = edit(s, 'func (b CrawlBinding) Validate() error {', '''// V6.2: local HTTP lab origins only. Registration remains operator-controlled.
var crawlLabTarget = regexp.MustCompile(`^http://host\\.docker\\.internal:(5000|51[0-9]{2})/?$`)

func validCrawlLabTarget(raw string) bool {
	return crawlLabTarget.MatchString(raw)
}

func (b CrawlBinding) Validate() error {''', 'binding helper')
    old = '''	target, err := url.Parse(b.TargetURL)

	if err != nil ||
		target.Scheme != "http" ||
		target.Hostname() != "host.docker.internal" ||
		target.Port() != "5000" ||
		target.User != nil ||
		(target.Path != "" && target.Path != "/") ||
		target.RawQuery != "" ||
		target.Fragment != "" {
		return fmt.Errorf("invalid lab target URL")
	}'''
    return edit(s, old, '''	if !validCrawlLabTarget(b.TargetURL) {
		return fmt.Errorf("invalid lab target URL: use host.docker.internal:5000 or 5100-5199 (HTTP origin only)")
	}''', 'binding target')

def manager(s):
    s = edit(s, 'import os\n', 'import os\nimport re\n', 'manager imports')
    s = edit(s, 'def valid_tag(value):\n    return (\n        bool(value)\n        and value.isascii()\n        and all(33 <= ord(c) <= 126 for c in value)\n    )', PY_VALIDATION + '''def valid_tag(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is not None''', 'manager tag')
    start = '''    target = urlsplit(target_url)

    if (
        not project_id
        or target.scheme != "http"
        or not target.hostname
        or target.username is not None
        or target.password is not None
        or target.path not in ("", "/")
        or target.query
        or target.fragment
    ):
        raise ValueError("Invalid project or HTTP target origin")

    target.port  # Validate port format'''
    s = edit(s, start, '''    if not valid_tag(project_id) or not valid_lab_target(target_url):
        raise ValueError("Use a valid project ID and approved local HTTP lab origin (5000 or 5100-5199)")
    target_url = target_url.rstrip("/")''', 'manager input')
    s = edit(s, '        if not valid_tag(account_tag):', '''        if not valid_tag(project_id) or not valid_lab_target(target_url):
            raise ValueError("Invalid project or local HTTP lab origin")
        target_url = target_url.rstrip("/")
        if not valid_tag(account_tag):''', 'manager direct entry')
    s = edit(s, 'from urllib.parse import urlsplit\n', '', 'manager unused import')
    return edit(s, 'ARTEX MULTI-PORT CRAWLING MANAGER V5', 'ARTEX MULTI-PORT CRAWLING MANAGER V6.2', 'manager version')

def register(s):
    s = edit(s, 'def verify_proxy_identity(session):', PY_VALIDATION + 'def verify_proxy_identity(session):', 'registry helper')
    s = edit(s, 'from urllib.parse import urlsplit\n', '', 'registry unused import')
    return edit(s, '''    target = urlsplit(session["target_url"])

    if (
        target.scheme != "http"
        or target.netloc != "host.docker.internal:5000"
        or target.path not in ("", "/")
        or target.query
        or target.fragment
    ):
        raise ValueError("Invalid Lab target")''', '''    if not valid_lab_target(session.get("target_url")):
        raise ValueError("Invalid local HTTP lab origin (5000 or 5100-5199)")''', 'registry target')

def addon(s):
    s = edit(s, 'import os\n', 'import os\nimport re\n', 'proxy imports')
    return edit(s, '''target = urlsplit(TARGET_URL)

if (
    target.scheme != "http"
    or not target.hostname
    or target.username is not None
    or target.password is not None
    or target.path not in ("", "/")
    or target.query
    or target.fragment
):
    raise ValueError("Invalid HTTP target origin")''', PY_VALIDATION + '''if not valid_lab_target(TARGET_URL):
    raise ValueError("Invalid local HTTP lab origin (5000 or 5100-5199)")

target = urlsplit(TARGET_URL)''', 'proxy target')

def frontend(s):
    start = s.index('function CreateTaskSheet({')
    end = s.index('\n}\n', start) + 2
    c = s[start:end]
    if 'V6_MANAGED_CRAWLING_UI' not in c:
        raise ValueError('V6.1 UI marker missing')
    pairs = [
        ('    port: number;\n    password: string;', '    port: number;\n    target: string;\n    password: string;'),
        ('  const crawlTarget = "http://host.docker.internal:5000";', '  // V6_2_LOCAL_TARGET: target comes from the registered manifest, never a free-form override.\n  const crawlTarget = crawlAccounts[0]?.target ?? "";'),
        ('        const port = row.proxy_port;', '        const port = row.proxy_port;\n        const target = row.target_url;\n        const targetPattern = /^http:\\/\\/host\\.docker\\.internal:(5000|51[0-9]{2})\\/?$/;'),
        ('            (role !== "admin" && role !== "user") ||', '            typeof role !== "string" || !ident.test(role) ||'),
        ('            (row.target_url !== crawlTarget && row.target_url !== `${crawlTarget}/`)) {\n          throw new Error("Invalid session or target unsupported by V5.2");', '            typeof target !== "string" || targetPattern.exec(target)?.[0] !== target) {\n          throw new Error("Invalid session or unsupported local HTTP lab target");'),
        ('        return { session, project, account, role, port, password: "" };', '        return { session, project, account, role, port, target: target.replace(/\\/$/, ""), password: "" };'),
        ('          new Set(rows.map((r) => r.project)).size !== 1) {\n        throw new Error("Duplicate sessions, ports, accounts or mixed projects");', '          new Set(rows.map((r) => r.project)).size !== 1 ||\n          new Set(rows.map((r) => r.target)).size !== 1) {\n        throw new Error("Duplicate sessions, ports, accounts or mixed projects/targets");'),
        ('Invalid manifest. Use the registered Lab V2 batch (1–2 accounts).', 'Invalid manifest. Use one registered local HTTP lab batch (1–2 accounts, same target).'),
        ('Authorized Lab V2 API discovery for ${row.account}', 'Authorized local lab API discovery for ${row.account}'),
        ('Authorized Lab V2 ${row.role} account', 'Authorized local lab ${row.role} account'),
        ('Observe actual HTTP requests and deduplicate API endpoints by method and path.', 'Observe only HTTP requests from this assigned account, role and current run; exclude old or unverified traffic. Deduplicate API endpoints by method and path.'),
        ('<Input id="crawl-target" value={crawlTarget} readOnly />', '<Input id="crawl-target" value={crawlTarget} placeholder="Import a registered session manifest" readOnly />'),
        ('V6.1 uses the existing Lab V2 backend. Other targets and HTTPS are not enabled yet.', 'V6.2: target is read from the registered manifest. Local HTTP labs on port 5000 or 5100–5199 only; HTTPS is not enabled.'),
    ]
    for i, (old, new) in enumerate(pairs):
        c = edit(c, old, new, f'frontend {i+1}')
    return s[:start] + c + s[end:]

GO_TEST = '''package server

import "testing"

func TestCrawlV62LabTargets(t *testing.T) {
    for _, v := range []string{"http://host.docker.internal:5000", "http://host.docker.internal:5100", "http://host.docker.internal:5199/"} {
        if !validCrawlLabTarget(v) { t.Errorf("valid origin rejected: %q", v) }
    }
    for _, v := range []string{"https://host.docker.internal:5100", "http://example.com:5100", "http://host.docker.internal:5001", "http://host.docker.internal:8788", "http://host.docker.internal:9200", "http://host.docker.internal:5200", "http://host.docker.internal:5100/login", "http://host.docker.internal:5100?", "http://host.docker.internal:5100#", "http://user@host.docker.internal:5100", "http://host.docker.internal:5100\\n"} {
        if validCrawlLabTarget(v) { t.Errorf("invalid origin accepted: %q", v) }
    }
    s := CrawlSession{SessionID:"v62-session", ProjectID:"PRJ-V62", AccountTag:"test01", RoleTag:"viewer", ProxyPort:8081, ProxyURL:"http://host.docker.internal:8081", TargetURL:"http://host.docker.internal:5100", PID:123}
    if err := s.Validate(); err != nil { t.Fatal(err) }
    s.TargetURL = "http://host.docker.internal:5001"
    if err := s.Validate(); err == nil { t.Fatal("out-of-scope session accepted") }
}
'''


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    root = Path.cwd()
    poc = root.parent / 'crawler-poc'
    files = {root/'server/crawl_binding.go': binding, poc/'manager/proxy_manager.py': manager,
             poc/'manager/register_sessions.py': register, poc/'proxy/tag_proxy_v4.py': addon,
             root/'web/src/app/(main)/function/tasks/page.tsx': frontend}
    test = root/'server/crawl_v62_target_test.go'
    try:
        if not (root/'go.mod').is_file() or not (root/'web/src/lib/api.ts').is_file():
            raise ValueError('run from ARTEX root')
        if test.exists():
            raise ValueError('V6.2 test file already exists; inspect existing changes before reapplying')
        outputs = {}
        for p, transform in files.items():
            if p.is_symlink():
                raise ValueError(f'refusing symlink {p}')
            raw = p.read_bytes()
            text = raw.decode('utf-8').replace('\r\n','\n')
            result = transform(text)
            if p.suffix == '.py':
                ast.parse(result, filename=str(p))
                tree = ast.parse(result)
                helper = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'valid_lab_target')
                scope = {'re': re}
                exec(compile(ast.Module(body=[helper],type_ignores=[]),str(p),'exec'),scope)
                f = scope['valid_lab_target']
                for good in ('http://host.docker.internal:5000','http://host.docker.internal:5100','http://host.docker.internal:5199/'):
                    if not f(good): raise ValueError(f'{p}: valid target rejected')
                for bad in ('http://example.com:5100','https://host.docker.internal:5100','http://host.docker.internal:5001','http://host.docker.internal:8788','http://host.docker.internal:5200','http://host.docker.internal:5100?','http://host.docker.internal:5100#','http://host.docker.internal:5100/login','http://a@host.docker.internal:5100','http://host.docker.internal:5100\n',None):
                    if f(bad): raise ValueError(f'{p}: invalid target accepted')
            if b'\r\n' in raw and raw.count(b'\r\n') == raw.count(b'\n'):
                result = result.replace('\n','\r\n')
            outputs[p] = result.encode('utf-8')
        if args.check:
            print('PASS: All anchors matched; Python syntax and local-target checks passed; no files changed.')
            return
        backup = Path.home()/'artex-v6-backup'/('v62-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
        for p in files:
            dest = backup/p.relative_to(root.parent)
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(p,dest)
        written = []
        try:
            for p, data in outputs.items():
                written.append(p)
                p.write_bytes(data)
            with test.open('x',encoding='utf-8') as f:
                f.write(GO_TEST)
        except Exception:
            for p in written:
                shutil.copy2(backup/p.relative_to(root.parent),p)
            raise
        print('PASS: V6.2 local HTTP target patch applied.')
        print('Backup:',backup)
        for p in (*files,test): print('Modified:',p)
    except (OSError,ValueError,SyntaxError,StopIteration) as e:
        sys.exit(f'STOP: {e}')

if __name__ == '__main__':
    main()
