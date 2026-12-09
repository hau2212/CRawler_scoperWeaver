#!/usr/bin/env python3
"""V6.3.5B: enforce task-derived scope at the four agent traffic tool handlers."""
import argparse, subprocess, shutil
from pathlib import Path
from datetime import datetime

SERVER = r'''package server

import (
    "context"
    "errors"
    "os"
    "path/filepath"
    "strconv"
    "strings"

    "github.com/Autumn-27/artex/agent"
    "github.com/Autumn-27/artex/intercept"
    "github.com/Autumn-27/artex/traffic"
)

var errCrawlAgentScope = errors.New("traffic task context unavailable")

// Resolve on each invocation, not on a global active-task selection. Both
// runtime contexts are server-created; disagreement is a hard denial.
func crawlTrafficTaskID(ctx context.Context) (string,error) {
    taskID := intercept.TrafficTaskIDFromContext(ctx)
    runID := agent.RunInfoFrom(ctx).TaskID
    if runID < 0 {return "",errCrawlAgentScope}
    if runID > 0 {
        id := strconv.FormatInt(runID,10)
        if taskID != "" && taskID != id {return "",errCrawlAgentScope}
        taskID = id
    }
    id,err:=strconv.ParseInt(taskID,10,64)
    if err!=nil || id<=0 || strconv.FormatInt(id,10)!=taskID {return "",errCrawlAgentScope}
    return taskID,nil
}

// A nil identity with nil error means STANDARD, not unrestricted access.
// A managed marker with missing/invalid binding must never downgrade to standard.
func (m *Manager) resolveAgentTrafficScope(ctx context.Context) (*traffic.CrawlProofIdentity,error) {
    id,err:=crawlTrafficTaskID(ctx)
    if err!=nil {return nil,errCrawlAgentScope}
    task,ok:=m.Task(id)
    if !ok || task==nil || task.ID!=id {return nil,errCrawlAgentScope}
    sessionID,managed,err:=managedCrawlSessionID(task.Description)
    if err!=nil {return nil,errCrawlAgentScope}
    path:=filepath.Join(m.dir,"crawl-bindings",id+".json")
    if !managed {
        // A binding without its marker is inconsistent, not a standard task.
        if _,err:=os.Lstat(path); !os.IsNotExist(err) {return nil,errCrawlAgentScope}
        return nil,nil
    }
    if !crawlPrivateDir(filepath.Dir(path)) || !crawlPrivateFile(path,16384) {return nil,errCrawlAgentScope}
    binding,err:=resolveCrawlBinding(m.dir,id)
    if err!=nil || binding.SessionID!=sessionID {return nil,errCrawlAgentScope}
    origin:=strings.TrimSuffix(binding.TargetURL,"/")
    identity,key,err:=crawlNativeProofResolver(m.dir)(sessionID,origin)
    clear(key)
    if err!=nil || identity.TaskID!=id {return nil,errCrawlAgentScope}
    return &identity,nil
}
'''
SERVER_TEST = r'''package server

import (
    "context"
    "encoding/json"
    "os"
    "path/filepath"
    "testing"

    "github.com/Autumn-27/artex/agent"
    "github.com/Autumn-27/artex/intercept"
)

func TestCrawlAgentScopeV63(t *testing.T) {
    d:=t.TempDir()
    for _,name:=range []string{"crawl-bindings","crawl-sessions","crawl-reservations","crawl-proof-keys"} {
        if err:=os.Mkdir(filepath.Join(d,name),0700);err!=nil{t.Fatal(err)}
    }
    m:=&Manager{dir:d,tasks:map[string]*Task{"1":{ID:"1",Description:crawlTaskDescription("s1","managed")},"2":{ID:"2",Description:"standard"}}}
    ctx:=func(id string) context.Context{return intercept.WithTaskContext(context.Background(),id,"worker",nil)}
    deny:=func(c context.Context){t.Helper(); if _,err:=m.resolveAgentTrafficScope(c);err==nil{t.Fatal("unexpected permission")}}
    deny(context.Background());deny(ctx("99"));deny(ctx("1"))
    deny(agent.WithRunInfo(ctx("1"),agent.RunInfo{TaskID:2}))
    if scope,err:=m.resolveAgentTrafficScope(ctx("2"));scope!=nil||err!=nil{t.Fatal("standard rejected",err)}
    s:=CrawlSession{SessionID:"s1",ProjectID:"p1",AccountTag:"alice",RoleTag:"user",ProxyPort:8081,ProxyURL:"http://host.docker.internal:8081",TargetURL:"http://host.docker.internal:5101",PID:123}
    write:=func(name string,data []byte){t.Helper();if err:=os.WriteFile(filepath.Join(d,name),data,0600);err!=nil{t.Fatal(err)}}
    data,err:=json.Marshal(s);if err!=nil{t.Fatal(err)}
    write("crawl-sessions/s1.json",data);write("crawl-reservations/s1.lock",nil);write("crawl-proof-keys/s1.key",make([]byte,32))
    if err:=saveCrawlBinding(filepath.Join(d,"crawl-bindings"),s.ToBinding("1"));err!=nil{t.Fatal(err)}
    for _,c:=range []context.Context{ctx("1"),agent.WithRunInfo(context.Background(),agent.RunInfo{TaskID:1}),agent.WithRunInfo(ctx("1"),agent.RunInfo{TaskID:1})} {
        scope,err:=m.resolveAgentTrafficScope(c)
        if err!=nil||scope==nil||scope.TaskID!="1"||scope.SessionID!="s1"||scope.AccountTag!="alice" {t.Fatal("managed rejected",err)}
    }
    m.tasks["1"].Description="marker removed";deny(ctx("1"))
    m.tasks["1"].Description=crawlTaskDescription("s1","managed")
    if err:=os.Remove(filepath.Join(d,"crawl-proof-keys/s1.key"));err!=nil{t.Fatal(err)};deny(ctx("1"))
    t.Log("PASS: context mismatch, unknown task, valid managed and standard, missing key, marker removal")
}
'''
HELPER = r'''
// CrawlAgentScopeResolver is a trusted backend callback. A nil identity means
// standard agent (unowned traffic only). An error denies the call.
type CrawlAgentScopeResolver func(context.Context) (*CrawlProofIdentity,error)

func (t *Traffic) ToolsForAgent(resolve CrawlAgentScopeResolver) []actool.CoreTool {
    return t.toolsForScopeResolver(nil,func(ctx context.Context)(*crawlOwnership,error){
        if resolve==nil{return nil,errCrawlReadDenied}
        identity,err:=resolve(ctx)
        if err!=nil{return nil,errCrawlReadDenied}
        if identity==nil{return &crawlOwnership{},nil}
        o:=crawlOwnership(*identity)
        u,err:=url.Parse(o.TargetOrigin)
        if err!=nil||o.validate(u)!=nil{return nil,errCrawlReadDenied}
        return &o,nil
    })
}

// nil is reserved for the operator factory. A zero scope is explicit legacy-
// only access for standard agents. Managed scope uses all seven owner fields.
func crawlReadFilter(o *crawlOwnership)(string,[]any){
    if o==nil{return "1=1",nil}
    if *o==(crawlOwnership{}){
        return `crawl_task_id IS NULL AND crawl_session_id IS NULL AND crawl_project_id IS NULL AND crawl_account_tag IS NULL AND crawl_role_tag IS NULL AND crawl_proxy_port IS NULL AND crawl_target_origin IS NULL`,nil
    }
    return crawlReadPredicate,o.readArgs()
}
'''
TRAFFIC_TEST = r'''package traffic

import (
    "testing"
    "strings"
)

func TestCrawlStandardAgentScopeV63(t *testing.T){
    tr,err:=Open(t.TempDir(),"127.0.0.1:0");if err!=nil{t.Fatal(err)};defer tr.Close()
    exec:=func(q string,args ...any){t.Helper();if _,err:=tr.db.Exec(q,args...);err!=nil{t.Fatal(err)}}
    for _,id:=range []string{"legacy","managed"}{
        exec(`INSERT INTO exchanges(id,ts,host,method,url_template,url,status,content_type,req_len,resp_len,path) VALUES(?,1,'host.docker.internal','GET','/profile','http://host.docker.internal:5101/profile',200,'text/plain',0,1,'')`,id)
    }
    o:=crawlOwnership{TaskID:"1",SessionID:"s1",ProjectID:"p1",AccountTag:"alice",RoleTag:"user",ProxyPort:8081,TargetOrigin:"http://host.docker.internal:5101"}
    exec(`UPDATE exchanges SET crawl_task_id=?,crawl_session_id=?,crawl_project_id=?,crawl_account_tag=?,crawl_role_tag=?,crawl_proxy_port=?,crawl_target_origin=? WHERE id='managed'`,o.readArgs()...)
    legacy:=&crawlOwnership{}
    rows,err:=tr.queryScoped(legacy,"host.docker.internal:5101","","",0,10)
    if err!=nil||len(rows)!=1||rows[0].ID!="legacy"{t.Fatal("standard scope leak",rows,err)}
    if tr.checkCrawlRead(legacy,"managed",false)!=errCrawlReadDenied||tr.checkCrawlRead(legacy,"legacy",false)!=nil{t.Fatal("direct ID policy failed")}
    h:=strings.Repeat("a",64);exec(`INSERT INTO blob_refs(hash,exchange_id) VALUES(?,'managed')`,h)
    if tr.checkCrawlRead(legacy,h,true)!=errCrawlReadDenied{t.Fatal("managed blob leaked")}
    if len(tr.ToolsForAgent(nil))!=4{t.Fatal("missing tools")}
    t.Log("PASS: standard agents see legacy only; managed IDs and blobs denied")
}
'''

def replace(s,a,b):
    if s.count(a)!=1: raise ValueError(f'anchor count {s.count(a)}: {a[:130]!r}')
    return s.replace(a,b,1)

def transform(src):
    out=dict(src)
    n='traffic/traffic.go'; s=out[n]
    s=replace(s,'q += ` AND ` + crawlReadPredicate\n\t\targs = append(args, scope.readArgs()...)','predicate, scopeArgs := crawlReadFilter(scope)\n q += ` AND ` + predicate\n args = append(args, scopeArgs...)')
    anchor='func (t *Traffic) toolsForScope(scope *crawlOwnership) []actool.CoreTool {'
    s=replace(s,anchor,anchor+'\n return t.toolsForScopeResolver(scope,nil)\n}\n\nfunc (t *Traffic) toolsForScopeResolver(fixed *crawlOwnership, resolve func(context.Context)(*crawlOwnership,error)) []actool.CoreTool {\n resolveScope:=func(ctx context.Context)(*crawlOwnership,error){if resolve!=nil{return resolve(ctx)};return fixed,nil}')
    start=s.index('func (t *Traffic) toolsForScopeResolver(')
    tail=s[start:];head=s[:start]
    old='Run: func(_ context.Context, in json.RawMessage, _ *actool.ToolContext) (actool.Result, error) {'
    new='Run: func(ctx context.Context, in json.RawMessage, _ *actool.ToolContext) (actool.Result, error) {\n scope, err := resolveScope(ctx)\n if err != nil { return actool.Errorf(errCrawlReadDenied.Error()),nil }'
    if tail.count(old)!=4: raise ValueError('expected exactly four tool handlers, found '+str(tail.count(old)))
    out[n]=head+tail.replace(old,new)
    n='traffic/crawl_scoped_tools.go';s=out[n]
    s=replace(s,'import (','import (\n "context"')
    s=replace(s,'q := `SELECT EXISTS(SELECT 1 FROM exchanges WHERE ` + crawlReadPredicate','predicate, args := crawlReadFilter(o)\n q := `SELECT EXISTS(SELECT 1 FROM exchanges WHERE ` + predicate')
    s=replace(s,'append(o.readArgs(), value)...','append(args, value)...')
    out[n]=s+'\n'+HELPER
    n='server/manager.go';out[n]=replace(out[n],'return m.traffic.Tools()','return m.traffic.ToolsForAgent(m.resolveAgentTrafficScope)')
    n='intercept/intercept.go';s=out[n]
    a='func taskInfoFromCtx(ctx context.Context) (taskID, agentName string) {'
    out[n]=replace(s,a,'// TrafficTaskIDFromContext exposes the server-owned task identity, not tool input.\nfunc TrafficTaskIDFromContext(ctx context.Context) string {\n id,_:=taskInfoFromCtx(ctx);return id\n}\n\n'+a)
    return {**out,**NEW}

NEW={'server/crawl_agent_traffic_scope.go':SERVER,'server/crawl_agent_traffic_scope_test.go':SERVER_TEST,'traffic/crawl_standard_agent_scope_test.go':TRAFFIC_TEST}
FILES=['traffic/traffic.go','traffic/crawl_scoped_tools.go','server/manager.go','intercept/intercept.go']
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');a=p.parse_args();root=Path.cwd()
    if not (root/'server/crawl_native_proof.go').is_file():raise SystemExit('STOP: ARTEX V6.3.5A required')
    if any((root/n).exists() for n in NEW):raise SystemExit('STOP: new files already exist')
    try:out=transform({n:(root/n).read_text() for n in FILES})
    except (OSError,ValueError) as e:raise SystemExit('STOP: '+str(e))
    for n,s in out.items():
        r=subprocess.run(['gofmt'],input=s,text=True,capture_output=True)
        if r.returncode:raise SystemExit(n+': '+r.stderr)
        out[n]=r.stdout
    print('PASS: source anchors and Go syntax; runtime unchanged')
    if a.check:return
    backup=Path.home()/'artex-v6-backup'/datetime.now().strftime('v635b-%Y%m%d-%H%M%S-%f')
    for n in FILES:
        dest=backup/n;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/n,dest)
    try:
        for n,s in out.items():(root/n).write_text(s)
    except BaseException:
        for n in FILES:shutil.copy2(backup/n,root/n)
        for n in NEW:(root/n).unlink(missing_ok=True)
        raise
    print('PASS: agent tool scope wired; no runtime activation')
    print('Backup:',backup)
    for n in out:print('Updated:',n)
if __name__=='__main__':main()
