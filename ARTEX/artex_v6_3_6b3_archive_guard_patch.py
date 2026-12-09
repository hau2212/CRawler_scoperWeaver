#!/usr/bin/env python3
"""V6.3.6B.3: block host-wide archive/staged deletion of managed traffic."""
from pathlib import Path
from datetime import datetime
import argparse, shutil, subprocess

HELPER = r'''package traffic

import "errors"

var errCrawlHostArchive = errors.New("host contains managed crawl traffic; task-scoped archive required")

// Caller holds wmu. Legacy host archives cannot preserve ownership, so deny
// the entire operation before any export, delete or recovery side effect.
func (t *Traffic) checkCrawlHostArchiveLocked(hosts []string) error {
    for _, host := range hosts {
        var exists bool
        err := t.db.QueryRow(`SELECT EXISTS(SELECT 1 FROM exchanges WHERE host=? AND (crawl_task_id IS NOT NULL OR crawl_session_id IS NOT NULL OR crawl_project_id IS NOT NULL OR crawl_account_tag IS NOT NULL OR crawl_role_tag IS NOT NULL OR crawl_proxy_port IS NOT NULL OR crawl_target_origin IS NOT NULL))`, host).Scan(&exists)
        if err != nil { return err }
        if exists { return errCrawlHostArchive }
    }
    return nil
}
'''
TEST = r'''package traffic

import (
    "errors"
    "net/http"
    "net/url"
    "os"
    "path/filepath"
    "testing"
)

func TestCrawlHostArchiveGuardV63(t *testing.T) {
    tr, err := Open(t.TempDir(), "127.0.0.1:0")
    if err != nil { t.Fatal(err) }; defer tr.Close()
    a := crawlOwnership{TaskID:"13",SessionID:"s1",ProjectID:"p1",AccountTag:"alice",RoleTag:"user",ProxyPort:8081,TargetOrigin:"http://host.docker.internal:5101"}
    b := a; b.TaskID="14"; b.SessionID="s2"; b.AccountTag="admin"; b.RoleTag="admin"; b.ProxyPort=8082
    seed := func(origin string, o *crawlOwnership) {
        t.Helper(); u, err := url.Parse(origin+"/profile"); if err != nil {t.Fatal(err)}
        tr.recordViews(requestView{method:"GET",url:u,proto:"HTTP/1.1",crawlOwner:o},responseView{status:200,header:http.Header{"Content-Type":{"text/plain"}},body:[]byte("test")},nil)
    }
    seed(a.TargetOrigin,&a);seed(b.TargetOrigin,&b);seed(a.TargetOrigin,nil);seed("http://legacy.example",nil)
    count := func() int {t.Helper();var n int;if err:=tr.db.QueryRow(`SELECT COUNT(*) FROM exchanges`).Scan(&n);err!=nil{t.Fatal(err)};return n}
    if count()!=4 {t.Fatal("seed failed")}
    hosts:=[]string{"legacy.example","host.docker.internal"}
    dest:=filepath.Join(t.TempDir(),"export")
    if n,err:=tr.ExportHosts(hosts,dest);n!=0||!errors.Is(err,errCrawlHostArchive){t.Fatal("unsafe archive",n,err)}
    if _,err:=os.Stat(dest);!os.IsNotExist(err){t.Fatal("denied export created destination",err)}
    if stage,err:=tr.StageDeleteHostsExactForArchive(hosts,1,13);stage!=nil||!errors.Is(err,errCrawlHostArchive){if stage!=nil{_ = stage.Rollback()};t.Fatal("unsafe archive deletion",err)}
    if stage,err:=tr.StageDeleteHostsExact(hosts);stage!=nil||!errors.Is(err,errCrawlHostArchive){if stage!=nil{_ = stage.Rollback()};t.Fatal("unsafe staged deletion",err)}
    tr.wmu.Lock(); err=tr.deleteArchivedHosts(hosts);tr.wmu.Unlock()
    if !errors.Is(err,errCrawlHostArchive)||count()!=4{t.Fatal("unsafe recovery deletion",err)}
    if n,err:=tr.ExportHosts([]string{"legacy.example"},dest);err!=nil||n!=1{t.Fatal("legacy export failed",n,err)}
    stage,err:=tr.StageDeleteHostsExactForArchive([]string{"legacy.example"},2,13)
    if err!=nil{t.Fatal(err)};if err:=stage.Rollback();err!=nil{t.Fatal(err)}
    if count()!=4 {t.Fatal("traffic lost")}
    t.Log("PASS: mixed-host archive and staged/recovery deletion denied; legacy archive preserved")
}
'''
NEW={'traffic/crawl_archive_guard.go':HELPER,'traffic/crawl_archive_guard_test.go':TEST}

def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f'expected one anchor, found {s.count(a)}: {a[:120]!r}')
    return s.replace(a,b,1)

def transform(traffic, archive):
    # Guard both archive and ordinary staged exact-host deletion; the latter is
    # also used by task deletion. Do not change direct operator DeleteAll/DeleteHost.
    anchor='\t// Exact hosts are known up front, so their directories are derived directly'
    traffic=once(traffic,anchor,'\tif err := t.checkCrawlHostArchiveLocked(unique); err != nil { return abort(err) }\n\n'+anchor)
    anchor='func (t *Traffic) deleteArchivedHosts(hosts []string) error {'
    traffic=once(traffic,anchor,anchor+'\n if err := t.checkCrawlHostArchiveLocked(hosts); err != nil { return err }')
    a='''\tif err := os.MkdirAll(filepath.Join(dir, "blobs"), 0o700); err != nil {
		return 0, err
	}
	t.wmu.Lock()
	defer t.wmu.Unlock()
	unique := uniqueArchiveHosts(hosts)'''
    b='''\tt.wmu.Lock()
	defer t.wmu.Unlock()
	unique := uniqueArchiveHosts(hosts)
    if len(unique) == 0 { return 0,nil }
    if err := t.checkCrawlHostArchiveLocked(unique); err != nil { return 0,err }
    if err := os.MkdirAll(filepath.Join(dir, "blobs"), 0o700); err != nil { return 0,err }'''
    archive=once(archive,a,b)
    return {'traffic/traffic.go':traffic,'traffic/archive.go':archive,**NEW}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');a=p.parse_args();r=Path.cwd()
    for name in ['go.mod','traffic/crawl_ownership_capture.go','server/crawl_snapshot_scope.go']:
        if not (r/name).is_file():raise SystemExit('STOP: missing '+name)
    if any((r/n).exists() for n in NEW):raise SystemExit('STOP: patch already applied or files exist')
    out=transform((r/'traffic/traffic.go').read_text(),(r/'traffic/archive.go').read_text())
    for n,s in out.items():out[n]=subprocess.run(['gofmt'],input=s,text=True,capture_output=True,check=True).stdout
    print('PASS: anchors and Go syntax; no runtime changes')
    if a.check:return
    backup=Path.home()/'artex-v6-backup'/('v636b3-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    for n in out:
        if (r/n).exists():
            b=backup/n;b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(r/n,b)
    try:
        for n,s in out.items():(r/n).write_text(s)
    except Exception:
        for n in out:
            if (backup/n).exists():shutil.copy2(backup/n,r/n)
            else:(r/n).unlink(missing_ok=True)
        raise
    print('Backup:',backup)
    for n in out:print('Updated:',n)
    print('NOTE: temporary deny of managed host archive/staged deletion; not task-scoped archive implementation')
if __name__=='__main__':main()
