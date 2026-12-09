#!/usr/bin/env python3
"""Protect managed traffic from unscoped direct DeleteHost and DeleteAll."""
import argparse
from datetime import datetime
from pathlib import Path
import shutil
import subprocess

GUARD = '''package traffic

import "errors"

var errCrawlUnscopedDelete = errors.New("deletion includes managed crawl traffic; task-scoped deletion required")

// Called with wmu held. Match the exact predicate used by the ensuing delete.
// An incomplete ownership record is protected too. No filesystem or database
// mutation occurs until the check has succeeded.
func (t *Traffic) checkCrawlBulkDeleteLocked(where string, args ...any) error {
    var exists bool
    err := t.db.QueryRow(`SELECT EXISTS(SELECT 1 FROM exchanges WHERE (`+where+`) AND (crawl_task_id IS NOT NULL OR crawl_session_id IS NOT NULL OR crawl_project_id IS NOT NULL OR crawl_account_tag IS NOT NULL OR crawl_role_tag IS NOT NULL OR crawl_proxy_port IS NOT NULL OR crawl_target_origin IS NOT NULL))`, args...).Scan(&exists)
    if err != nil { return err }
    if exists { return errCrawlUnscopedDelete }
    return nil
}
'''
TEST = '''package traffic

import (
    "errors"
    "net/http"
    "net/url"
    "testing"
)

func TestCrawlBulkDeleteGuardV63(t *testing.T) {
    tr, err := Open(t.TempDir(), "127.0.0.1:0")
    if err != nil { t.Fatal(err) }
    defer tr.Close()
    a := crawlOwnership{TaskID:"13",SessionID:"s1",ProjectID:"p1",AccountTag:"alice",RoleTag:"user",ProxyPort:8081,TargetOrigin:"http://host.docker.internal:5101"}
    b := a; b.TaskID="14"; b.SessionID="s2"; b.AccountTag="admin"; b.RoleTag="admin"; b.ProxyPort=8082
    seed := func(origin string, o *crawlOwnership) {
        t.Helper()
        u, err := url.Parse(origin+"/profile"); if err != nil {t.Fatal(err)}
        tr.recordViews(requestView{method:"GET",url:u,proto:"HTTP/1.1",crawlOwner:o},responseView{status:200,header:http.Header{"Content-Type":{"text/plain"}},body:[]byte("test-body")},nil)
    }
    seed(a.TargetOrigin,&a); seed(b.TargetOrigin,&b); seed(a.TargetOrigin,nil); seed("http://legacy.example",nil)
    check := func(total, managed int) {
        t.Helper()
        var n, m, bodies int
        if err:=tr.db.QueryRow(`SELECT COUNT(*),COUNT(crawl_task_id) FROM exchanges`).Scan(&n,&m);err!=nil{t.Fatal(err)}
        if err:=tr.db.QueryRow(`SELECT COUNT(*) FROM exchange_bodies`).Scan(&bodies);err!=nil{t.Fatal(err)}
        if n!=total||m!=managed||bodies!=total{t.Fatalf("counts: exchanges=%d managed=%d bodies=%d",n,m,bodies)}
    }
    check(4,2)
    // Host matching is a substring LIKE predicate in the legacy implementation.
    for _, host:=range []string{"host.docker.internal","docker","%","","_"} {
        if n,err:=tr.DeleteHost(host);n!=0||!errors.Is(err,errCrawlUnscopedDelete){t.Fatalf("unsafe host deletion %q: %d %v",host,n,err)}
        check(4,2)
    }
    if n,bytes,err:=tr.DeleteAll();n!=0||bytes!=0||!errors.Is(err,errCrawlUnscopedDelete){t.Fatal("unsafe global deletion",n,bytes,err)}
    check(4,2)
    if n,err:=tr.DeleteHost("legacy.example");n!=1||err!=nil{t.Fatal("legacy deletion failed",n,err)}
    check(3,2)
    // A separate legacy-only store still supports global cleanup.
    legacy,err:=Open(t.TempDir(),"127.0.0.1:0");if err!=nil{t.Fatal(err)};defer legacy.Close()
    u,err:=url.Parse("http://legacy.example/profile");if err!=nil{t.Fatal(err)}
    legacy.recordViews(requestView{method:"GET",url:u,proto:"HTTP/1.1"},responseView{status:200,header:http.Header{"Content-Type":{"text/plain"}},body:[]byte("legacy")},nil)
    if n,_,err:=legacy.DeleteAll();n!=1||err!=nil{t.Fatal("legacy global deletion failed",n,err)}
    if n,err:=legacy.Count();n!=0||err!=nil{t.Fatal("legacy rows remain",n,err)}
    t.Log("PASS: managed bulk deletion denied; mixed-host rows and bodies preserved; legacy deletion works")
}
'''
NEW={'traffic/crawl_bulk_delete_guard.go':GUARD,'traffic/crawl_bulk_delete_guard_test.go':TEST}

def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f'expected one anchor, got {s.count(a)}: {a[:100]!r}')
    return s.replace(a,b,1)

def transform(s):
    a='''func (t *Traffic) DeleteHost(host string) (int64, error) {
\tlike := "%" + host + "%"
\tt.wmu.Lock()
\tdefer t.wmu.Unlock()
'''
    s=once(s,a,a+'''\tif err := t.checkCrawlBulkDeleteLocked(`host LIKE ?`, like); err != nil { return 0, err }
''')
    a='''func (t *Traffic) DeleteAll() (deleted int64, reclaimed int64, err error) {
\tt.wmu.Lock()
\tdefer t.wmu.Unlock()
'''
    s=once(s,a,a+'''\tif err := t.checkCrawlBulkDeleteLocked(`1=1`); err != nil { return 0, 0, err }
''')
    return {'traffic/traffic.go':s,**NEW}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');a=p.parse_args();r=Path.cwd()
    for n in ('go.mod','traffic/crawl_archive_guard.go','server/crawl_direct_bind_test.go'):
        if not (r/n).is_file():raise SystemExit('STOP: missing prerequisite '+n)
    if any((r/n).exists() for n in NEW):raise SystemExit('STOP: patch already applied or file exists')
    out=transform((r/'traffic/traffic.go').read_text())
    for n,s in out.items():out[n]=subprocess.run(['gofmt'],input=s,text=True,capture_output=True,check=True).stdout
    print('PASS: anchors and Go syntax; no runtime changes')
    if a.check:return
    backup=Path.home()/'artex-v6-backup'/('v636b5-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup.mkdir(parents=True)
    for n in out:
        if (r/n).exists():
            dest=backup/n;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(r/n,dest)
    for n,s in out.items():
        (r/n).write_text(s);print('Updated:',n)
    print('Backup:',backup)
    print('NOTE: direct bulk deletion only; HTTP authorization, scoped HAR and worker isolation unchanged')

if __name__=='__main__':main()
