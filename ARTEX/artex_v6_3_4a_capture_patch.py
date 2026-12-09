#!/usr/bin/env python3
"""V6.3.4A: transactional ownership persistence; no runtime DB or proxy changes."""
import argparse
from datetime import datetime
from pathlib import Path
import shutil
import subprocess

OWNER = 'package traffic\n\nimport (\n    "database/sql"\n    "fmt"\n    "net/url"\n    "regexp"\n    "strconv"\n)\n\n// crawlOwnership is internal capture metadata, not a client header or a tool\n// argument. Only a future authenticated ingress resolver may populate it in\n// production. Legacy/imported exchanges keep nil ownership.\ntype crawlOwnership struct {\n    ProjectID string\n    TaskID string\n    SessionID string\n    AccountTag string\n    RoleTag string\n    ProxyPort int\n    TargetOrigin string\n}\n\nvar crawlOwnerIdentifier = regexp.MustCompile(`^[A-Za-z0-9_-]{1,128}$`)\nvar crawlOwnerOrigin = regexp.MustCompile(`^http://host\\.docker\\.internal:(5000|51[0-9]{2})$`)\n\nfunc (o *crawlOwnership) validate(u *url.URL) error {\n    if o == nil { return nil }\n    for _, value := range []string{o.ProjectID, o.SessionID, o.AccountTag, o.RoleTag} {\n        if !crawlOwnerIdentifier.MatchString(value) { return fmt.Errorf("invalid crawl ownership identifier") }\n    }\n    id, err := strconv.ParseInt(o.TaskID, 10, 64)\n    if err != nil || id <= 0 || strconv.FormatInt(id, 10) != o.TaskID { return fmt.Errorf("invalid crawl ownership task") }\n    if o.ProxyPort < 8081 || o.ProxyPort > 8180 { return fmt.Errorf("invalid crawl ownership proxy port") }\n    if !crawlOwnerOrigin.MatchString(o.TargetOrigin) || u == nil || u.User != nil || u.Opaque != "" || u.Scheme+"://"+u.Host != o.TargetOrigin {\n        return fmt.Errorf("crawl ownership target mismatch")\n    }\n    return nil\n}\n\n// persistCrawlOwnership runs only inside the transaction that inserted the new\n// exchange. A failure aborts the entire capture (metadata, body, FTS, trace).\n// It must never be called as an asynchronous backfill or an ownership transfer.\nfunc persistCrawlOwnership(tx *sql.Tx, id string, o *crawlOwnership) error {\n    if o == nil { return nil }\n    res, err := tx.Exec(`UPDATE exchanges SET crawl_project_id=?,crawl_task_id=?,crawl_session_id=?,crawl_account_tag=?,crawl_role_tag=?,crawl_proxy_port=?,crawl_target_origin=? WHERE id=? AND crawl_session_id IS NULL`,\n        o.ProjectID,o.TaskID,o.SessionID,o.AccountTag,o.RoleTag,o.ProxyPort,o.TargetOrigin,id)\n    if err != nil { return err }\n    n, err := res.RowsAffected()\n    if err != nil { return err }\n    if n != 1 { return fmt.Errorf("crawl ownership requires one new exchange") }\n    return nil\n}\n'
TEST = 'package traffic\n\nimport (\n    "net/http"\n    "net/url"\n    "testing"\n)\n\nfunc TestCrawlOwnershipCaptureV63(t *testing.T) {\n    tr, err := Open(t.TempDir(), "127.0.0.1:0")\n    if err != nil { t.Fatal(err) }\n    defer tr.Close()\n    u, err := url.Parse("http://host.docker.internal:5101/api/test")\n    if err != nil { t.Fatal(err) }\n    a := crawlOwnership{ProjectID:"p1",TaskID:"13",SessionID:"s1",AccountTag:"alice",RoleTag:"user",ProxyPort:8093,TargetOrigin:"http://host.docker.internal:5101"}\n    b := crawlOwnership{ProjectID:"p1",TaskID:"14",SessionID:"s2",AccountTag:"admin",RoleTag:"admin",ProxyPort:8094,TargetOrigin:"http://host.docker.internal:5101"}\n    rq := requestView{method:"GET",url:u,proto:"HTTP/1.1",header:http.Header{"X-Account-Tag":{"alice"},"X-Role-Tag":{"user"}}}\n    rs := responseView{status:200,header:http.Header{"Content-Type":{"text/plain"}},body:[]byte("local evidence")}\n    count := func(q string, args ...any) int { t.Helper(); var n int; if err:=tr.db.QueryRow(q,args...).Scan(&n); err!=nil { t.Fatal(err) }; return n }\n    rq.crawlOwner=&a\n    tr.recordViews(rq,rs,nil)\n    rq.crawlOwner=&b\n    tr.recordViews(rq,rs,nil)\n    rq.crawlOwner=nil\n    // Identical account headers alone never create ownership.\n    tr.recordViews(rq,rs,nil)\n    if err := tr.RecordExternal(ExternalExchange{Method:"GET",URL:u.String(),Status:200,ResponseBody:"external"}); err!=nil { t.Fatal(err) }\n    rq.crawlOwner=&a\n    sid,err:=tr.recordStreamStart(rq,rs,"sse",nil)\n    if err!=nil { t.Fatal(err) }\n    if count(`SELECT count(*) FROM exchanges WHERE crawl_task_id=\'13\' AND crawl_session_id=\'s1\' AND crawl_project_id=\'p1\' AND crawl_account_tag=\'alice\' AND crawl_role_tag=\'user\' AND crawl_proxy_port=8093 AND crawl_target_origin=\'http://host.docker.internal:5101\'`) != 2 { t.Fatal("alice metadata incorrect") }\n    if count(`SELECT count(*) FROM exchanges WHERE crawl_task_id=\'14\' AND crawl_session_id=\'s2\'`) != 1 { t.Fatal("admin metadata incorrect") }\n    if count(`SELECT count(*) FROM exchanges WHERE crawl_session_id IS NULL`) != 2 { t.Fatal("untrusted capture acquired ownership") }\n    if count(`SELECT count(*) FROM exchanges WHERE id=? AND crawl_session_id=\'s1\'`,sid)!=1 { t.Fatal("stream ownership missing") }\n    if count(`SELECT count(*) FROM exchanges e JOIN exchange_bodies b ON e.id=b.id`)!=5 { t.Fatal("missing bodies") }\n    wrong:=a; wrong.TargetOrigin="http://host.docker.internal:5102"\n    rq.crawlOwner=&wrong\n    tr.recordViews(rq,rs,nil)\n    if _,err:=tr.recordStreamStart(rq,rs,"sse",nil); err==nil { t.Fatal("out-of-origin stream accepted") }\n    bad:=a; bad.SessionID=""\n    rq.crawlOwner=&bad\n    tr.recordViews(rq,rs,nil)\n    if count(`SELECT count(*) FROM exchanges`)!=5 { t.Fatal("invalid identity was stored") }\n    // Force the owner write to fail inside a real capture transaction.\n    if _,err:=tr.db.Exec(`CREATE TRIGGER test_owner_reject BEFORE UPDATE OF crawl_session_id ON exchanges WHEN NEW.crawl_session_id=\'s1\' BEGIN SELECT RAISE(ABORT,\'test rollback\'); END;`); err!=nil { t.Fatal(err) }\n    rq.crawlOwner=&a\n    tr.recordViews(rq,rs,nil)\n    if _,err:=tr.recordStreamStart(rq,rs,"sse",nil); err==nil { t.Fatal("stream ignored failed ownership") }\n    if count(`SELECT count(*) FROM exchanges`)!=5 || count(`SELECT count(*) FROM exchange_bodies`)!=5 { t.Fatal("partial capture survived ownership failure") }\n    t.Log("PASS: HTTP/stream ownership atomic, external and header-only unowned, origin check, rollback")\n}\n'
FILES = ('traffic/traffic.go', 'traffic/stream.go')
NEW = {'traffic/crawl_ownership_capture.go': OWNER, 'traffic/crawl_ownership_capture_test.go': TEST}

def replace(s, a, b):
    if s.count(a)!=1:
        raise ValueError(f'Expected one anchor {a[:120]!r}, got {s.count(a)}')
    return s.replace(a,b,1)

def transform(src):
    out=dict(src)
    a=out[FILES[0]]
    if 'ensureCrawlOwnershipSchema(ctx, conn)' not in a or 'func (t *Traffic) newExchangeID(now time.Time) (string, error)' not in a:
        raise ValueError('V6.3.2 and V6.3.3 required')
    a=replace(a,'type requestView struct {\n','type requestView struct {\n\t// Internal metadata only; never populated from unverified headers.\n\tcrawlOwner *crawlOwnership\n')
    start='func (t *Traffic) writeViews(rq requestView, rs responseView, lines []rewrite.TraceLine) *ftsJob {\n'
    a=replace(a,start,start+'\tif err := rq.crawlOwner.validate(rq.url); err != nil {\n\t\tslog.Error("[traffic] invalid crawl ownership", "err", err)\n\t\treturn nil\n\t}\n')
    point='\trowid, err := res.LastInsertId()\n'
    a=replace(a,point,'\tif err := persistCrawlOwnership(tx, id, rq.crawlOwner); err != nil {\n\t\tfail("writing crawl ownership", err)\n\t\treturn nil\n\t}\n'+point)
    out[FILES[0]]=a
    b=out[FILES[1]]
    start='func (t *Traffic) recordStreamStart(rq requestView, rs responseView, kind string, lines []rewrite.TraceLine) (string, error) {\n'
    b=replace(b,start,start+'\tif err := rq.crawlOwner.validate(rq.url); err != nil {\n\t\treturn "", err\n\t}\n')
    b=replace(b,point,'\tif err := persistCrawlOwnership(tx, id, rq.crawlOwner); err != nil {\n\t\treturn "", &recordError{"writing crawl ownership", err}\n\t}\n'+point)
    out[FILES[1]]=b
    out.update(NEW)
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');args=p.parse_args()
    root=Path.cwd()
    if not (root/'go.mod').is_file() or not (root/'traffic/crawl_ownership_schema.go').is_file() or not (root/'traffic/crawl_unique_identity_test.go').is_file():
        raise SystemExit('Run from ARTEX root after V6.3.3')
    if any((root/n).exists() for n in NEW): raise SystemExit('STOP: new file exists; no files changed')
    out=transform({n:(root/n).read_text() for n in FILES})
    for n,s in out.items():
        proc=subprocess.run(['gofmt'],input=s,text=True,capture_output=True)
        if proc.returncode: raise SystemExit(f'{n}: {proc.stderr}')
        out[n]=proc.stdout
    print('PASS: V6.3.4A anchors and Go syntax; no runtime DB touched')
    if args.check: return
    backup=Path.home()/'artex-v6-backup'/datetime.now().strftime('v634a-%Y%m%d-%H%M%S-%f')
    for n in FILES:
        dst=backup/n;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/n,dst)
    try:
        for n,s in out.items(): (root/n).write_text(s)
    except Exception:
        for n in FILES: shutil.copy2(backup/n,root/n)
        for n in NEW: (root/n).unlink(missing_ok=True)
        raise
    print('PASS: source patch applied; authenticated ingress is NOT enabled yet')
    print('Backup:',backup)
    for n in out: print('Modified:',n)
if __name__=='__main__': main()
