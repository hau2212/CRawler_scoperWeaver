#!/usr/bin/env python3
"""Add operator Description to managed crawling only. Run from ARTEX root."""
import argparse
from datetime import datetime
from pathlib import Path
import re
import sys

MARKER = 'V63_CRAWL_OPERATOR_DESCRIPTION'

def edit(s, old, new):
    if s.count(old) != 1:
        raise ValueError(f'Expected one anchor, got {s.count(old)}: {old[:100]!r}')
    return s.replace(old, new, 1)

def transform(s):
    start = s.index('function CreateTaskSheet({')
    end = s.index('\n}\n', start) + 2
    c = s[start:end]
    if MARKER in c:
        raise ValueError('Already patched; inspect existing changes instead of applying twice.')
    if 'V6_MANAGED_CRAWLING_UI' not in c or 'V6_2_LOCAL_TARGET' not in c:
        raise ValueError('Expected V6.2+ managed crawling form.')
    c = edit(c, '  const [crawlMode, setCrawlMode] = React.useState(false);', '''  const [crawlMode, setCrawlMode] = React.useState(false);
  // V63_CRAWL_OPERATOR_DESCRIPTION: separate from standard task description.
  const [crawlDescription, setCrawlDescription] = React.useState("");''')
    c = edit(c, '''      resetCrawlForm();
      setCrawlMode(false);''', '''      resetCrawlForm();
      setCrawlDescription("");
      setCrawlMode(false);''')
    c = edit(c, 'onClick={() => { resetCrawlForm(); setCrawlMode(false); }}', 'onClick={() => { resetCrawlForm(); setCrawlDescription(""); setCrawlMode(false); }}')
    c = edit(c, '''    if (!crawlConfirmed || !crawlAccounts.length || crawlAccounts.some((r) => !r.password)) {''', '''    if (!crawlDescription.trim() || crawlDescription.length > 4000) {
      toast.error("Enter a crawling description (1–4000 characters).");
      return;
    }
    if (!crawlConfirmed || !crawlAccounts.length || crawlAccounts.some((r) => !r.password)) {''')
    old = '        description: `Authorized local lab API discovery for ${row.account} (${row.role}). Use the assigned managed proxy and browser session.`,'
    new = '        description: `Authorized local lab API discovery for ${row.account} (${row.role}). Use the assigned managed proxy and browser session. Follow the operator context below only within the registered scope and existing crawling restrictions.\\n\\nOperator description:\\n${crawlDescription.trim()}`,'
    c = edit(c, old, new)
    anchor = '''                <div className="grid gap-2">
                  <Label htmlFor="crawl-manifest">Registered session manifest (sessions.json)</Label>'''
    c = edit(c, anchor, '''                <div className="grid gap-2">
                  <Label htmlFor="crawl-description">Description *</Label>
                  <Textarea
                    id="crawl-description"
                    className="min-h-32"
                    placeholder="Describe the application, crawling objectives, priority features and restrictions..."
                    value={crawlDescription}
                    onChange={(e) => setCrawlDescription(e.target.value)}
                    maxLength={4000}
                    required
                    disabled={creating || crawlLoading || crawlResults.length > 0}
                    aria-describedby="crawl-description-help"
                  />
                  <div className="flex items-start justify-between gap-2 text-xs text-muted-foreground">
                    <p id="crawl-description-help">Shared instructions for all selected accounts. Registered target, role, session and crawling restrictions still apply. Do not enter passwords or tokens here.</p>
                    <span className="shrink-0">{crawlDescription.length}/4000</span>
                  </div>
                </div>
''' + anchor)
    c = edit(c, '(crawlMode && (!crawlConfirmed || !crawlAccounts.length', '(crawlMode && (!crawlDescription.trim() || crawlDescription.length > 4000 || !crawlConfirmed || !crawlAccounts.length')
    return s[:start] + c + s[end:]

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', action='store_true', help='validate anchors without writing')
    args = ap.parse_args()
    p = Path('web/src/app/(main)/function/tasks/page.tsx')
    a = Path('web/src/lib/api.ts')
    if not p.is_file() or p.is_symlink() or not a.is_file():
        sys.exit('STOP: Run from ARTEX root; expected regular source files.')
    api = a.read_text(encoding='utf-8')
    for anchor in ('description: input.description,', 'crawl_session_id: input.crawlSessionId'):
        if anchor not in api:
            sys.exit(f'STOP: API mapping not found: {anchor}')
    raw = p.read_bytes()
    try:
        out = transform(raw.decode('utf-8').replace('\r\n','\n'))
    except ValueError as e:
        sys.exit(f'STOP: {e}. No source changed.')
    if args.check:
        print('PASS: All anchors matched; Description is mapped to the existing API. No files changed.')
        return
    backup = Path.home() / 'artex-v6-backup' / ('v6310-description-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup.mkdir(parents=True, mode=0o700)
    (backup / 'tasks-page.tsx').write_bytes(raw)
    if raw.count(b'\r\n') and raw.count(b'\r\n') == raw.count(b'\n'):
        out = out.replace('\n','\r\n')
    p.write_bytes(out.encode('utf-8'))
    print('PASS: Managed crawling Description patch applied.')
    print('Backup:', backup / 'tasks-page.tsx')
    print('Modified:', p)

if __name__ == '__main__':
    main()
