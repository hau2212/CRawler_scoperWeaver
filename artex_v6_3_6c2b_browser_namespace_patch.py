#!/usr/bin/env python3
"""Separate managed Playwright temporary/socket directories, not an OS sandbox."""
import argparse
import os
from datetime import datetime
from pathlib import Path
import shutil
import subprocess
import tempfile

HEADING = '## ARTEX Browser Runtime Configuration'
OLD = 'export TMPDIR="$HOME/pw-tmp"'
NEW = '''# Keep the same temporary/socket namespace across calls for this worker only.
: "${ARTEX_CRAWL_SESSION:?Missing crawl session}"
: "${ARTEX_CRAWL_PROXY:?Missing crawl proxy}"
: "${HOME:?Missing executor home}"
if [[ ! "$ARTEX_CRAWL_SESSION" =~ ^[A-Za-z0-9_-]{1,256}$ ]]; then
    echo "Invalid crawl browser session" >&2
    exit 1
fi
case "$ARTEX_CRAWL_PROXY" in
    http://host.docker.internal:808[1-9]|http://host.docker.internal:80[9][0-9]|http://host.docker.internal:81[0-7][0-9]|http://host.docker.internal:8180) ;;
    *) echo "Invalid managed crawl proxy" >&2; exit 1 ;;
esac
pw_namespace=$(printf '%s' "$ARTEX_CRAWL_SESSION" | sha256sum) || exit 1
pw_namespace=${pw_namespace:0:32}
export TMPDIR="$HOME/pw-tmp/$pw_namespace"'''
OLD_MK = 'mkdir -p "$TMPDIR"\nchmod 700 "$TMPDIR"'
NEW_MK = '''if [[ -L "$HOME/pw-tmp" || -L "$TMPDIR" ]]; then
    echo "Unexpected browser temp symlink" >&2
    exit 1
fi
(umask 077; mkdir -p -- "$TMPDIR") || exit 1
chmod 700 -- "$TMPDIR" || exit 1'''
NOTE = '''
For managed crawling, keep `TMPDIR` unchanged for every invocation of the
same worker and always call `playwright-cli -s="$ARTEX_CRAWL_SESSION" ...`.
Use the current task/intent working directory for artifacts. Close only the
assigned session; do not use global browser cleanup, attach to another
session, reuse another profile, or override the assigned proxy. This is
namespace separation, not a security boundary between same-UID workers.
'''

def transform(src):
    if src.count(HEADING) != 1:
        raise SystemExit('STOP: browser runtime heading missing or ambiguous')
    before, section = src.split(HEADING, 1)
    # Modify only the first fenced Bash block in the custom runtime section.
    first = section.find('```bash\n')
    end = section.find('\n```', first + 8)
    if first < 0 or end < 0:
        raise SystemExit('STOP: expected managed Bash block not found')
    block = section[first+8:end]
    if block.count(OLD) != 1 or block.count(OLD_MK) != 1:
        raise SystemExit('STOP: current temp setup differs; no changes')
    if 'export PLAYWRIGHT_MCP_PROXY_SERVER="$ARTEX_CRAWL_PROXY"' not in block:
        raise SystemExit('STOP: managed proxy configuration not found; no changes')
    block = block.replace(OLD, NEW, 1).replace(OLD_MK, NEW_MK, 1)
    subprocess.run(['bash', '-n'], input=block, text=True, check=True)
    updated = before + HEADING + section[:first+8] + block + section[end:end+4] + '\n' + NOTE + section[end+4:]
    return updated, block

def test(block):
    with tempfile.TemporaryDirectory(prefix='artex-browser-check-') as tmp:
        env = dict(os.environ, HOME=tmp)
        def run(session, proxy='http://host.docker.internal:8081', success=True):
            e = dict(env, ARTEX_CRAWL_SESSION=session, ARTEX_CRAWL_PROXY=proxy)
            p = subprocess.run(['bash', '-c', block+'\nprintf "%s" "$TMPDIR"'], env=e, text=True, capture_output=True)
            if not success:
                assert p.returncode != 0, 'invalid configuration accepted'
                return
            assert p.returncode == 0, p.stderr
            d = Path(p.stdout)
            assert d.is_dir() and d.stat().st_mode & 0o777 == 0o700
            return d
        a = run('session-admin-exp10-worker-i1')
        assert a == run('session-admin-exp10-worker-i1')
        b = run('session-user-exp11-worker-i1', 'http://host.docker.internal:8082')
        c = run('session-admin-exp10-worker-i2')
        assert len({a,b,c}) == 3
        run('', success=False)
        run('../bad', success=False)
        run('session-admin', 'http://host.docker.internal:8788', success=False)
        run('session-admin', 'http://host.docker.internal:8181', success=False)
    print('PASS: stable per-worker temp paths, distinct namespaces, mode 0700, invalid session/proxy rejected (shell fixture only)')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    p = Path('skills/playwright-cli/SKILL.md')
    if not Path('go.mod').is_file() or not p.is_file():
        raise SystemExit('STOP: run from ARTEX root')
    updated, block = transform(p.read_text())
    test(block)
    if args.check:
        print('PASS: source anchors and Bash syntax; no changes')
        return
    backup = Path.home()/'artex-v6-backup'/('v636c2b-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup.mkdir(parents=True)
    shutil.copy2(p, backup/'SKILL.md')
    p.write_text(updated)
    print('Updated:', p)
    print('Backup:', backup)
    print('NOTE: skill-level namespace only; no browser runtime, filesystem or network isolation proof')

if __name__ == '__main__':
    main()
