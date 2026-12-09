#!/usr/bin/env python3
"""Scope task fact provenance; no runtime activation or database migration."""
import argparse, subprocess, shutil
from datetime import datetime
from pathlib import Path

WRAPPER = '''package server

import (
    "context"
    "github.com/Autumn-27/artex/intercept"
)

// The task ID is supplied by agentsForTask, never by a model argument.
// Resolve again on every lookup so invalid/revoked bindings fail closed.
type crawlFactLookup struct {
    manager *Manager
    taskID string
}

func (l crawlFactLookup) ResponseContaining(lines []string, from, to int64) (string,bool,error) {
    if l.manager == nil || l.manager.traffic == nil { return "",false,nil }
    ctx := intercept.WithTaskContext(context.Background(),l.taskID,"fact-provenance",nil)
    scope,err := l.manager.resolveAgentTrafficScope(ctx)
    if err != nil {return "",false,err}
    return l.manager.traffic.ResponseContainingForAgent(scope,lines,from,to)
}
'''
TEST = '''package traffic

import (
    "net/http"
    "net/url"
    "testing"
    "time"
)

func TestCrawlFactScopeV63(t *testing.T) {
    tr,err:=Open(t.TempDir(),"127.0.0.1:0")
    if err!=nil {t.Fatal(err)}
    defer tr.Close()
    if !tr.fts {t.Fatal("FTS required for fact scope test")}
    u,err:=url.Parse("http://host.docker.internal:5101/profile")
    if err!=nil {t.Fatal(err)}
    a:=crawlOwnership{TaskID:"13",ProjectID:"p1",SessionID:"s1",AccountTag:"alice",RoleTag:"user",ProxyPort:8081,TargetOrigin:"http://host.docker.internal:5101"}
    b:=a; b.TaskID="14";b.SessionID="s2";b.AccountTag="admin";b.RoleTag="admin";b.ProxyPort=8082
    seed:=func(o *crawlOwnership, text string){t.Helper();tr.recordViews(requestView{method:"GET",url:u,proto:"HTTP/1.1",crawlOwner:o},responseView{status:200,header:http.Header{"Content-Type":{"text/plain"}},body:[]byte(text)},nil)}
    seed(&a,"alice-only-marker shared-marker")
    for i:=0;i<10;i++ {seed(&b,"admin-only-marker shared-marker")}
    seed(nil,"legacy-only-marker shared-marker")
    from,to:=time.Now().Unix()-60,time.Now().Unix()+60
    aa,bb:=CrawlProofIdentity(a),CrawlProofIdentity(b)
    check:=func(o *CrawlProofIdentity, word,task string, expected bool){
        t.Helper();id,ok,err:=tr.ResponseContainingForAgent(o,[]string{word},from,to)
        if err!=nil||ok!=expected {t.Fatalf("%s: %s %v %v",word,id,ok,err)}
        if !ok {return};var got string
        if err:=tr.db.QueryRow(`SELECT COALESCE(crawl_task_id,'') FROM exchanges WHERE id=?`,id).Scan(&got);err!=nil||got!=task {t.Fatalf("wrong owner: %q %v",got,err)}
    }
    check(&aa,"shared-marker","13",true);check(&bb,"shared-marker","14",true);check(nil,"shared-marker","",true)
    check(&aa,"admin-only-marker","",false);check(&bb,"alice-only-marker","",false);check(&aa,"legacy-only-marker","",false);check(nil,"alice-only-marker","",false)
    bad:=aa;bad.SessionID="";if _,_,err:=tr.ResponseContainingForAgent(&bad,[]string{"shared-marker"},from,to);err==nil{t.Fatal("invalid scope accepted")}
    t.Log("PASS: scoped fact provenance, same target, foreign and legacy denial, filtering before LIMIT")
}
'''

def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f'expected exactly one anchor: {a[:120]!r}; got {s.count(a)}')
    return s.replace(a,b,1)

def transform(src):
    out=dict(src)
    n='traffic/traffic.go';s=out[n]
    a='func (t *Traffic) ResponseContaining(lines []string, fromTS, toTS int64) (id string, ok bool, err error) {'
    s=once(s,a,a+'''
    return t.responseContainingScoped(nil,lines,fromTS,toTS)
}

// ResponseContainingForAgent accepts only a server-resolved scope. Nil means
// legacy-only access, not the unrestricted operator lookup.
func (t *Traffic) ResponseContainingForAgent(identity *CrawlProofIdentity,lines []string,fromTS,toTS int64)(string,bool,error){
    o:=crawlOwnership{}
    if identity!=nil {
        o=crawlOwnership(*identity)
        u,err:=url.Parse(o.TargetOrigin)
        if err!=nil||o.validate(u)!=nil{return "",false,errCrawlReadDenied}
    }
    return t.responseContainingScoped(&o,lines,fromTS,toTS)
}

func (t *Traffic) responseContainingScoped(scope *crawlOwnership,lines []string,fromTS,toTS int64)(id string,ok bool,err error){''')
    a='''rows, qerr := t.db.Query(`SELECT id FROM exchanges
WHERE ts>=? AND ts<=? AND `+cond+`
ORDER BY ts DESC LIMIT 8`, fromTS, toTS, arg)'''
    b='''predicate, scopeArgs := crawlReadFilter(scope)
        args := append([]any{fromTS,toTS,arg},scopeArgs...)
        rows, qerr := t.db.Query(`SELECT id FROM exchanges
WHERE ts>=? AND ts<=? AND `+cond+` AND (`+predicate+`)
ORDER BY ts DESC LIMIT 8`, args...)'''
    s=once(s,a,b)
    # Revalidate before retrieving candidate content. Unique IDs cannot be reassigned
    # through the V6.3 capture paths; further import/archive audit remains necessary.
    s=once(s,'for _, cand := range ids {\n\t\t\t_, resp, gerr := t.Get(cand)','for _, cand := range ids {\n            if err:=t.checkCrawlRead(scope,cand,false);err!=nil {continue}\n\t\t\t_, resp, gerr := t.Get(cand)')
    out[n]=s
    n='server/task_llm.go';s=out[n]
    for who in ('wk','pl','main'):
        s=once(s,who+'.SetFactTraffic(s.m.traffic)',who+'.SetFactTraffic(crawlFactLookup{manager:s.m,taskID:t.ID})')
    out[n]=s
    out['server/crawl_fact_scope.go']=WRAPPER
    out['traffic/crawl_fact_scope_test.go']=TEST
    return out

def main():
    p=argparse.ArgumentParser();p.add_argument('--check',action='store_true');a=p.parse_args();root=Path.cwd()
    for n in ('go.mod','server/crawl_agent_traffic_scope.go','traffic/crawl_scoped_tools.go'):
        if not (root/n).is_file():raise SystemExit('FAIL: missing '+n)
    paths=['traffic/traffic.go','server/task_llm.go'];src={n:(root/n).read_text() for n in paths}
    out=transform(src)
    for n,s in out.items():
        if n not in src and (root/n).exists():raise SystemExit('FAIL: file already exists '+n)
        out[n]=subprocess.run(['gofmt'],input=s,text=True,capture_output=True,check=True).stdout
    print('PASS: source anchors and Go syntax; no runtime changes')
    if a.check:return
    backup=Path.home()/'artex-v6-backup'/('v636a-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    for n in paths:
        dest=backup/n;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/n,dest)
    try:
        for n,s in out.items():(root/n).write_text(s)
    except Exception:
        for n in paths:shutil.copy2(backup/n,root/n)
        for n in out:
            if n not in src:(root/n).unlink(missing_ok=True)
        raise
    print('Backup:',backup)
    for n in out:print('Updated:',n)
if __name__=='__main__':main()
