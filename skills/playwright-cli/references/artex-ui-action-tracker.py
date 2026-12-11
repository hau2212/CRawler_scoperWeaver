#!/usr/bin/env python3
"""Generate a single action Playwright CLI run-code file for an approved lab.
This does not execute browser actions or write server-owned evidence.
"""
import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

TEMPLATE = r'''async page => {
  const cfg = __CONFIG__;
  const record = {version: 1, source: 'agent_browser_observation',
    correlation_status: 'unverified', action_id: cfg.action_id,
    browser_session: cfg.browser_session, target_origin: cfg.origin,
    action_type: cfg.action_type, action_status: 'not_started',
    before_path: null, after_path: null, started_at_ms: null, action_ended_at_ms: null,
    ended_at_ms: null, dropped_requests: 0, out_of_scope_requests: 0,
    requests: []};
  const seen = new Map();
  let phase = 'action';
  const boundedPath = value => {
    try {
      const u = new URL(value);
      if (u.origin !== cfg.origin || u.username || u.password || u.pathname.length > 2048) return null;
      return u.pathname;
    } catch (_) { return null; }
  };
  const onRequest = req => {
    try {
      const path = boundedPath(req.url());
      if (path === null) { record.out_of_scope_requests++; return; }
      if (seen.has(req)) return;
      if (record.requests.length >= 200) { record.dropped_requests++; return; }
      const method = req.method();
      const resource = req.resourceType();
      if (!/^[A-Z]{1,16}$/.test(method) || !/^[a-z]{1,32}$/.test(resource)) { record.dropped_requests++; return; }
      const item = {sequence: record.requests.length + 1, method, path,
        resource_type: resource, observed_at_ms: Date.now(), phase,
        status: null, failed: false};
      seen.set(req, item); record.requests.push(item);
    } catch (_) { record.dropped_requests++; }
  };
  const onResponse = res => {
    try {
      const item = seen.get(res.request());
      const status = res.status();
      if (item && Number.isInteger(status) && status >= 100 && status <= 599) item.status = status;
    } catch (_) { /* incomplete observation */ }
  };
  const onFailed = req => { const item = seen.get(req); if (item) item.failed = true; };
  const listeners = [['request', onRequest], ['response', onResponse], ['requestfailed', onFailed]];
  const installed = [];
  record.before_path = boundedPath(page.url());
  if (record.before_path === null && !(cfg.action_type === 'navigate' && page.url() === 'about:blank')) {
    record.action_status = 'scope_mismatch'; return record;
  }
  try {
    for (const [event, fn] of listeners) { page.on(event, fn); installed.push([event, fn]); }
    record.started_at_ms = Date.now();
    try {
      if (cfg.action_type === 'click') {
        // Exact accessible name, no force, no generated selector or JS execution.
        await page.getByRole(cfg.role, {name: cfg.name, exact: true}).click({timeout: 5000});
      } else if (cfg.action_type === 'navigate') {
        await page.goto(cfg.origin + cfg.path, {timeout: 5000, waitUntil: 'domcontentloaded'});
      } else { throw new Error('unsupported action'); }
      record.action_status = 'completed';
    } catch (_) { record.action_status = 'failed'; }
    record.action_ended_at_ms = Date.now();
    phase = 'settle';
    // Bounded observation window, not a network-idle or causal guarantee.
    await new Promise(resolve => setTimeout(resolve, 750));
    record.after_path = boundedPath(page.url());
    if (record.after_path === null && record.action_status === 'completed') record.action_status = 'scope_mismatch';
  } catch (_) { record.action_status = 'failed'; }
  finally {
    for (const [event, fn] of installed) page.off(event, fn);
    record.ended_at_ms = Date.now();
  }
  return record;
}'''


HOST_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')


def canonical_origin(origin):
    """The registered target origin of the task: http(s)://host[:port], lower-case
    host, no default port, no userinfo/path/query/fragment. Any port and HTTPS
    are allowed (the managed proxy enforces the project scope); earlier versions
    only accepted http://host.docker.internal:5000 or 5100-5199."""
    if not isinstance(origin, str) or len(origin) > 300:
        return False
    try:
        u = urlsplit(origin)
        port = u.port
    except ValueError:
        return False
    if u.scheme not in ('http', 'https') or u.username or u.password or u.path or u.query or u.fragment:
        return False
    host = u.hostname or ''
    if not host or host != host.lower() or not all(HOST_LABEL.fullmatch(x) for x in host.split('.')):
        return False
    if port is not None and (port == {'http': 80, 'https': 443}[u.scheme] or not 0 < port < 65536):
        return False
    return origin == f"{u.scheme}://{host}" + (f":{port}" if port is not None else '')


def generate(action_id, origin, session, proxy, kind, role=None, name=None, path=None):
    if not re.fullmatch(r'[0-9a-f]{32}', action_id):
        raise ValueError('invalid action ID')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', session):
        raise ValueError('invalid assigned browser session')
    if not re.fullmatch(r'http://host\.docker\.internal:(808[1-9]|80[9][0-9]|81[0-7][0-9]|8180)', proxy):
        raise ValueError('invalid assigned proxy')
    if not canonical_origin(origin):
        raise ValueError('invalid approved target origin')
    cfg = dict(action_id=action_id, origin=origin, browser_session=session, action_type=kind)
    if kind == 'click':
        if role not in ('button', 'link', 'tab', 'menuitem') or not name or len(name) > 160 or any(ord(c)<32 or ord(c)==127 for c in name) or path is not None:
            raise ValueError('use a supported role and visible accessible name')
        cfg.update(role=role, name=name)
    elif kind == 'navigate':
        if not path or not path.startswith('/') or path.startswith('//') or any(c in path for c in '\\?#') or any(ord(c)<33 or ord(c)==127 for c in path) or len(path)>2048 or role is not None or name is not None:
            raise ValueError('use a same-origin path without query or fragment')
        u = urlsplit(origin + path)
        if u.netloc != urlsplit(origin).netloc:
            raise ValueError('invalid path')
        cfg['path'] = path
    else:
        raise ValueError('unsupported action type')
    return TEMPLATE.replace('__CONFIG__', json.dumps(cfg, ensure_ascii=True), 1) + '\n'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--action-id', required=True)
    p.add_argument('--origin', required=True)
    p.add_argument('--type', required=True, choices=['click','navigate'])
    p.add_argument('--role')
    p.add_argument('--name')
    p.add_argument('--path')
    a = p.parse_args()
    try:
        code = generate(a.action_id, a.origin, os.environ.get('ARTEX_CRAWL_SESSION',''), os.environ.get('ARTEX_CRAWL_PROXY',''), a.type, a.role, a.name, a.path)
        dest = Path('ui-action-' + a.action_id + '.js')
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            f.write(code)
        print(dest)
    except (ValueError, OSError):
        p.exit(1, 'Action tracker generation refused; check assigned session, origin, action and destination.\n')

if __name__ == '__main__':
    main()
