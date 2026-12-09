#!/usr/bin/env python3
"""V6.3.3: collision-resistant HTTP exchange IDs; no runtime DB changes."""
import argparse
from datetime import datetime
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess

TEST = r'''package traffic

import (
    "net/http"
    "net/url"
    "regexp"
    "sync"
    "testing"
    "time"
)

func TestCrawlUniqueTrafficIDV63(t *testing.T) {
    now := time.Unix(1796510000, 0)
    ids := make(chan string, 12000)
    var wg sync.WaitGroup
    for i := 0; i < 4; i++ {
        wg.Add(1)
        go func() {
            defer wg.Done()
            // Independent recorder instances simulate fresh process counters.
            tr := &Traffic{}
            for j := 0; j < 3000; j++ {
                id, err := tr.newExchangeID(now)
                if err != nil { t.Error(err); return }
                ids <- id
            }
        }()
    }
    wg.Wait()
    close(ids)
    seen := map[string]bool{}
    valid := regexp.MustCompile(`^1796510000-[0-9a-f]{32}$`)
    for id := range ids {
        if !valid.MatchString(id) || seen[id] { t.Fatalf("invalid or duplicate id: %s", id) }
        seen[id] = true
    }
    if len(seen) != 12000 { t.Fatalf("generated %d IDs", len(seen)) }
}

func TestCrawlTrafficNoOverwriteV63(t *testing.T) {
    tr, err := Open(t.TempDir(), "127.0.0.1:0")
    if err != nil { t.Fatal(err) }
    defer tr.Close()
    u, err := url.Parse("http://lab.local:5101/api/example")
    if err != nil { t.Fatal(err) }
    rq := requestView{method: "GET", url: u, proto: "HTTP/1.1", header: http.Header{}}
    rs := responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte("original response")}
    tr.recordViews(rq, rs, nil)
    if err := tr.RecordExternal(ExternalExchange{Method: "GET", URL: u.String(), Status: 200, ResponseBody: "external response"}); err != nil { t.Fatal(err) }
    if _, err := tr.recordStreamStart(rq, rs, "sse", nil); err != nil { t.Fatal(err) }
    var n int
    if err := tr.db.QueryRow(`SELECT count(DISTINCT id) FROM exchanges`).Scan(&n); err != nil || n != 3 { t.Fatalf("capture paths: %d %v", n, err) }
    id := "legacy-test-id"
    insert := func(body string) error {
        return tr.insertExchange(id, 1, "lab.local", "GET", "/", "http://lab.local/", 200, "text/plain", 0, len(body), "GET / HTTP/1.1", storedBody{}, "HTTP 200", storedBody{inline: []byte(body), index: body})
    }
    if err := insert("first body"); err != nil { t.Fatal(err) }
    if _, err := tr.db.Exec(`UPDATE exchanges SET crawl_project_id='p',crawl_task_id='13',crawl_session_id='s',crawl_account_tag='alice',crawl_role_tag='user',crawl_proxy_port=8093,crawl_target_origin='http://lab.local:5101' WHERE id=?`, id); err != nil { t.Fatal(err) }
    if err := insert("replacement body"); err == nil { t.Fatal("duplicate ID accepted") }
    var body, session string
    if err := tr.db.QueryRow(`SELECT CAST(b.resp_body AS TEXT), e.crawl_session_id FROM exchange_bodies b JOIN exchanges e ON e.id=b.id WHERE e.id=?`, id).Scan(&body, &session); err != nil { t.Fatal(err) }
    if body != "first body" || session != "s" { t.Fatal("duplicate changed original body or ownership") }
    t.Log("PASS: HTTP, external, stream capture; duplicate ID cannot replace existing body or ownership")
}
'''

FILES = ('traffic/traffic.go','traffic/external.go','traffic/stream.go')
NEW = 'traffic/crawl_unique_identity_test.go'

def replace(s, old, new):
    if s.count(old) != 1:
        raise ValueError(f'Expected exactly one anchor: {old[:100]!r}; found {s.count(old)}')
    return s.replace(old, new, 1)

def transform(src):
    out = dict(src)
    s = out[FILES[0]]
    if 'ensureCrawlOwnershipSchema(ctx, conn)' not in s:
        raise ValueError('Apply V6.3.2 schema first')
    s = replace(s, '"context"\n', '"context"\n\t"crypto/rand"\n')
    s = replace(s, '''// newExchangeID names a recorded exchange: unix seconds plus a rolling sequence.
func (t *Traffic) newExchangeID(now time.Time) string {
\tn := t.seq.Add(1)
\treturn fmt.Sprintf("%d-%04d", now.Unix(), n%10000)
}''', '''// newExchangeID keeps the timestamp prefix and adds 128 random bits. IDs
// no longer depend on a per-process counter or its reset/wrap behavior.
func (t *Traffic) newExchangeID(now time.Time) (string, error) {
\tvar b [16]byte
\tif _, err := rand.Read(b[:]); err != nil {
\t\treturn "", fmt.Errorf("generate traffic id: %w", err)
\t}
\treturn fmt.Sprintf("%d-%s", now.Unix(), hex.EncodeToString(b[:])), nil
}''')
    s = replace(s, '\tid := t.newExchangeID(now)\n', '\tid, err := t.newExchangeID(now)\n\tif err != nil {\n\t\tslog.Error("[traffic] failed to generate exchange id", "err", err)\n\t\treturn nil\n\t}\n')
    # Keep seq field: other code outside the exported source may use it.
    out[FILES[0]] = s
    s = out[FILES[1]]
    s = replace(s, '\tn := t.seq.Add(1)\n\tnow := time.Now()\n\tid := fmt.Sprintf("%d-%04d", now.Unix(), n%10000)\n', '\tnow := time.Now()\n\tid, err := t.newExchangeID(now)\n\tif err != nil {\n\t\treturn err\n\t}\n')
    out[FILES[1]] = s
    s = out[FILES[2]]
    s = replace(s, '\tid := t.newExchangeID(now)\n', '\tid, err := t.newExchangeID(now)\n\tif err != nil {\n\t\treturn "", err\n\t}\n')
    out[FILES[2]] = s
    for p in FILES:
        s = out[p]
        # The old cleanup intentionally supported replacement. A duplicate now
        # aborts the transaction before any body/trace/owner row can change.
        s, count = re.subn(r'\t// An id can repeat \(seconds plus a rolling counter\); the trace of the\n\t// exchange it replaces must not stay attached to this one\.\n\tif _, err := tx\.Exec\(`DELETE FROM exchange_rewrites WHERE exchange_id=\?`, id\); err != nil \{\n(?:\t\t[^\n]*\n)+\t\}\n', '', s)
        if count != 1: raise ValueError(f'{p}: expected one old trace cleanup block')
        s = replace(s, 'INSERT OR REPLACE INTO exchanges(id,ts,host,method,url_template,url,status,content_type,req_len,resp_len,path)', 'INSERT INTO exchanges(id,ts,host,method,url_template,url,status,content_type,req_len,resp_len,path)')
        # A duplicate parent row fails first. Child row conflicts must also fail,
        # not silently replace an orphan or pre-existing body.
        s = replace(s, 'INSERT OR REPLACE INTO exchange_bodies(id,req_head,req_body,req_blob,resp_head,resp_body,resp_blob)', 'INSERT INTO exchange_bodies(id,req_head,req_body,req_blob,resp_head,resp_body,resp_blob)')
        out[p] = s
    out[NEW] = TEST
    return out

def sql_test():
    with sqlite3.connect(':memory:') as db:
        db.executescript('CREATE TABLE exchanges(id TEXT PRIMARY KEY, owner TEXT); CREATE TABLE exchange_bodies(id TEXT PRIMARY KEY, body TEXT); INSERT INTO exchanges VALUES("same","s1"); INSERT INTO exchange_bodies VALUES("same","original");')
        try:
            with db:
                db.execute('INSERT INTO exchanges VALUES(?,?)', ('same','s2'))
                db.execute('INSERT INTO exchange_bodies VALUES(?,?)', ('same','replacement'))
        except sqlite3.IntegrityError: pass
        else: raise AssertionError('duplicate accepted')
        assert db.execute('SELECT * FROM exchanges').fetchall()==[('same','s1')]
        assert db.execute('SELECT * FROM exchange_bodies').fetchall()==[('same','original')]

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    root = Path.cwd()
    if not (root/'go.mod').is_file() or not (root/'traffic/crawl_ownership_schema.go').is_file():
        raise SystemExit('Run from ARTEX repo after V6.3.2')
    if (root/NEW).exists(): raise SystemExit(f'STOP: {NEW} exists; no files changed')
    src = {p:(root/p).read_text() for p in FILES}
    out = transform(src)
    # Reject unknown call sites rather than assuming the provided source is complete.
    proc = subprocess.run(['git','grep','-n','-E','newExchangeID\\(|INSERT OR REPLACE INTO exchanges\\(','--','*.go'],capture_output=True,text=True)
    if proc.returncode not in (0,1): raise SystemExit(proc.stderr)
    unknown = [line for line in proc.stdout.splitlines() if line.split(':',1)[0] not in FILES and not line.split(':',1)[0].endswith('_test.go')]
    if unknown: raise SystemExit('STOP: additional production call sites require review:\n'+'\n'.join(unknown))
    sql_test()
    # gofmt parses all staged source without resolving modules or compiling.
    for p,s in out.items():
        proc = subprocess.run(['gofmt'], input=s, capture_output=True,text=True)
        if proc.returncode: raise SystemExit(f'{p}: {proc.stderr}')
        out[p] = proc.stdout
    print('PASS: source anchors, Go syntax (gofmt), duplicate SQL rejection; no runtime database touched')
    if a.check: return
    backup = Path.home()/'artex-v6-backup'/datetime.now().strftime('v633-%Y%m%d-%H%M%S-%f')
    for p in FILES:
        dst = backup/p; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(root/p,dst)
    try:
        for p,s in out.items(): (root/p).write_text(s)
    except Exception:
        for p in FILES: shutil.copy2(backup/p,root/p)
        (root/NEW).unlink(missing_ok=True)
        raise
    print('PASS: V6.3.3 source patch applied')
    print('Backup:',backup)
    for p in out: print('Modified:',p)

if __name__ == '__main__': main()
