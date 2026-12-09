#!/usr/bin/env python3
"""V6.3.5A: scoped traffic tool factory; no runtime registration or DB migration."""
import argparse
from pathlib import Path
from datetime import datetime
import subprocess
import shutil

GO = r'''package traffic

import (
    "errors"
    "net/url"
    "strings"
    actool "github.com/Autumn-27/norma/tool"
)

// Scope is selected by trusted backend code, never by tool JSON arguments.
// A nil scope is reserved for the existing unscoped operator/legacy factory.
const crawlReadPredicate = `crawl_task_id=? AND crawl_session_id=? AND crawl_project_id=? AND crawl_account_tag=? AND crawl_role_tag=? AND crawl_proxy_port=? AND crawl_target_origin=?`

var errCrawlReadDenied = errors.New("traffic unavailable in this scope")

func (o *crawlOwnership) readArgs() []any {
    return []any{o.TaskID,o.SessionID,o.ProjectID,o.AccountTag,o.RoleTag,o.ProxyPort,o.TargetOrigin}
}

// ToolsForCrawl creates a fixed-scope tool set. The caller must resolve the
// identity from trusted task bindings. Invalid identity cannot fall back to Tools.
func (t *Traffic) ToolsForCrawl(identity CrawlProofIdentity) ([]actool.CoreTool,error) {
    o := crawlOwnership(identity)
    u, err := url.Parse(o.TargetOrigin)
    if err != nil || o.validate(u) != nil || t == nil || t.db == nil {
        return nil,errCrawlReadDenied
    }
    return t.toolsForScope(&o),nil
}

// Called under wmu by scoped detail readers, so normal capture/deletion cannot
// interleave the ownership check with reading the object. Missing and foreign
// objects deliberately have the same error; database errors fail closed too.
func (t *Traffic) checkCrawlRead(o *crawlOwnership, value string, blob bool) error {
    if o == nil { return nil }
    q := `SELECT EXISTS(SELECT 1 FROM exchanges WHERE `+crawlReadPredicate
    if blob {
        value = strings.ToLower(strings.TrimSpace(value))
        if !blobHashRe.MatchString(value) { return errCrawlReadDenied }
        q += ` AND EXISTS(SELECT 1 FROM blob_refs b WHERE b.exchange_id=exchanges.id AND b.hash=?))`
    } else {
        q += ` AND id=?)`
    }
    var ok bool
    if err := t.db.QueryRow(q,append(o.readArgs(),value)...).Scan(&ok); err != nil || !ok {
        return errCrawlReadDenied
    }
    return nil
}
'''
TEST = r'''package traffic

import (
    "strings"
    "testing"
)

func TestCrawlScopedTrafficV63(t *testing.T) {
    tr,err:=Open(t.TempDir(),"127.0.0.1:0")
    if err!=nil {t.Fatal(err)}
    defer tr.Close()
    a:=crawlOwnership{ProjectID:"p1",TaskID:"13",SessionID:"s1",AccountTag:"alice",RoleTag:"user",ProxyPort:8093,TargetOrigin:"http://host.docker.internal:5101"}
    b:=a; b.TaskID="14"; b.SessionID="s2"; b.AccountTag="admin"; b.RoleTag="admin"; b.ProxyPort=8094
    other:=a; other.ProjectID="p2"
    old:=a; old.SessionID="old"
    exec:=func(q string,args ...any){t.Helper(); if _,err:=tr.db.Exec(q,args...);err!=nil{t.Fatal(err)}}
    seed:=func(id string,ts int,o *crawlOwnership){
        t.Helper()
        exec(`INSERT INTO exchanges(id,ts,host,method,url_template,url,status,content_type,req_len,resp_len,path) VALUES(?,?,'host.docker.internal','GET','/profile','http://host.docker.internal:5101/profile',200,'text/plain',0,1,'')`,id,ts)
        if o!=nil {
            exec(`UPDATE exchanges SET crawl_task_id=?,crawl_session_id=?,crawl_project_id=?,crawl_account_tag=?,crawl_role_tag=?,crawl_proxy_port=?,crawl_target_origin=? WHERE id=?`,append(o.readArgs(),id)...)
        }
    }
    seed("a1",1,&a); seed("a2",2,&a); seed("b",3,&b); seed("other",4,&other); seed("old",5,&old); seed("legacy",6,nil)
    rows,err:=tr.queryScoped(&a,"host.docker.internal:5101","profile","",0,1)
    if err!=nil||len(rows)!=1||rows[0].ID!="a2" {t.Fatalf("scope before pagination: %v %v",rows,err)}
    rows,err=tr.queryScoped(&a,"host.docker.internal:5101","profile","",1,1)
    if err!=nil||len(rows)!=1||rows[0].ID!="a1" {t.Fatalf("second scoped page: %v %v",rows,err)}
    rows,err=tr.queryScoped(&a,"host.docker.internal:5101","profile","",2,1)
    if err!=nil||len(rows)!=0 {t.Fatalf("scope page leak: %v %v",rows,err)}
    rows,err=tr.queryScoped(&b,"host.docker.internal","","",0,10)
    if err!=nil||len(rows)!=1||rows[0].ID!="b" {t.Fatalf("admin scope: %v %v",rows,err)}
    if err:=tr.checkCrawlRead(&a,"a1",false);err!=nil {t.Fatal(err)}
    for _,id:=range []string{"b","other","old","legacy","absent"} {
        if tr.checkCrawlRead(&a,id,false)!=errCrawlReadDenied {t.Fatal("foreign exchange permitted",id)}
    }
    own,foreign,shared:=strings.Repeat("a",64),strings.Repeat("b",64),strings.Repeat("c",64)
    for _,ref:=range [][2]string{{own,"a1"},{foreign,"b"},{shared,"a1"},{shared,"b"}} {
        exec(`INSERT INTO blob_refs(hash,exchange_id) VALUES(?,?)`,ref[0],ref[1])
    }
    for _,h:=range []string{own,shared} {if err:=tr.checkCrawlRead(&a,h,true);err!=nil{t.Fatal(err)}}
    for _,h:=range []string{foreign,strings.Repeat("d",64),"bad"} {if tr.checkCrawlRead(&a,h,true)!=errCrawlReadDenied{t.Fatal("foreign blob permitted")}}
    tools,err:=tr.ToolsForCrawl(CrawlProofIdentity(a)); if err!=nil||len(tools)!=4 {t.Fatal("scoped tools missing",err)}
    a.SessionID=""
    if tools,err:=tr.ToolsForCrawl(CrawlProofIdentity(a));err==nil||len(tools)!=0{t.Fatal("invalid scope accepted")}
    t.Log("PASS: scoped pagination, exact identity, direct ID/blob denial, invalid scope rejected")
}
'''
FILE='traffic/traffic.go'
NEW={'traffic/crawl_scoped_tools.go':GO,'traffic/crawl_scoped_tools_test.go':TEST}

def replace(s,a,b):
    if s.count(a)!=1: raise ValueError(f'Expected one anchor {a[:100]!r}, found {s.count(a)}')
    return s.replace(a,b,1)

def transform(s):
    a='func (t *Traffic) query(host, contains, bodyContains string, page, limit int) ([]ExchangeMeta, error) {'
    s=replace(s,a,a+'\n return t.queryScoped(nil,host,contains,bodyContains,page,limit)\n}\n\nfunc (t *Traffic) queryScoped(scope *crawlOwnership,host, contains, bodyContains string,page,limit int)([]ExchangeMeta,error){')
    a='q := `SELECT id,ts,host,method,url_template,url,status,content_type,resp_len,path FROM exchanges WHERE 1=1`\n\targs := []any{}'
    s=replace(s,a,a+'\n if scope != nil { q += ` AND `+crawlReadPredicate; args=append(args,scope.readArgs()...) }')
    s=replace(s,'q += ` ORDER BY ts DESC LIMIT ? OFFSET ?`\n\targs = append(args, limit, page*limit)','q += ` ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?`\n\targs = append(args, limit, page*limit)')
    a='func (t *Traffic) Tools() []actool.CoreTool {'
    s=replace(s,a,a+'\n return t.toolsForScope(nil)\n}\n\nfunc (t *Traffic) toolsForScope(scope *crawlOwnership) []actool.CoreTool {')
    s=replace(s,'rows, err := t.query(a.Host, a.Contains, a.BodyContains, a.Page, a.Limit)','rows, err := t.queryScoped(scope,a.Host,a.Contains,a.BodyContains,a.Page,a.Limit)')
    for a,value,blob in [('req, resp, err := t.Get(a.ID)','a.ID','false'),('data, total, err := t.BlobRange(a.Hash, a.Offset, a.Length)','a.Hash','true'),('msgs, total, err := t.StreamMessagesByDirection(a.ID, a.Direction, a.Offset, a.Limit)','a.ID','false')]:
        s=replace(s,a,'if scope != nil {\n t.wmu.Lock(); defer t.wmu.Unlock()\n if err:=t.checkCrawlRead(scope,'+value+','+blob+');err!=nil {return actool.Errorf(errCrawlReadDenied.Error()),nil}\n }\n '+a)
    return {FILE:s,**NEW}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');args=p.parse_args()
    root=Path.cwd()
    if not (root/'traffic/crawl_native_proof.go').is_file() or not (root/'traffic/crawl_ownership_schema.go').is_file(): raise SystemExit('STOP: run from ARTEX root after V6.3.4')
    if any((root/n).exists() for n in NEW): raise SystemExit('STOP: new files already exist')
    out=transform((root/FILE).read_text())
    for n,s in out.items():
        proc=subprocess.run(['gofmt'],input=s,text=True,capture_output=True)
        if proc.returncode: raise SystemExit(n+': '+proc.stderr)
        out[n]=proc.stdout
    print('PASS: anchors and Go syntax; no runtime DB or tool registration changed')
    if args.check:return
    backup=Path.home()/'artex-v6-backup'/datetime.now().strftime('v635a-%Y%m%d-%H%M%S-%f')
    (backup/FILE).parent.mkdir(parents=True);shutil.copy2(root/FILE,backup/FILE)
    try:
        for n,s in out.items():(root/n).write_text(s)
    except Exception:
        shutil.copy2(backup/FILE,root/FILE)
        for n in NEW:(root/n).unlink(missing_ok=True)
        raise
    print('PASS: scoped tool factory added; not wired to agents yet')
    print('Backup:',backup)
    for n in out:print('Updated:',n)
if __name__=='__main__':main()
