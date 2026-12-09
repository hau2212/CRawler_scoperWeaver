#!/usr/bin/env python3
"""V6.3.6B.1: task-scoped raw evidence copying and explicit record/manual bind entry points."""
import argparse, shutil, subprocess
from pathlib import Path
from datetime import datetime

TRAFFIC = r'''package traffic

import (
    "context"
    "net/url"
)

type crawlEvidenceScopeKey struct{}

// WithCrawlEvidenceScope is for trusted server code. Nil identity explicitly
// means legacy-only. A missing context value is reserved for existing operator
// paths; those paths require a separate access audit.
func WithCrawlEvidenceScope(ctx context.Context, identity *CrawlProofIdentity) (context.Context, error) {
    o := crawlOwnership{}
    if identity != nil {
        o = crawlOwnership(*identity)
        u, err := url.Parse(o.TargetOrigin)
        if err != nil || o.validate(u) != nil { return nil, errCrawlReadDenied }
    }
    return context.WithValue(ctx, crawlEvidenceScopeKey{}, o), nil
}

func crawlEvidenceScope(ctx context.Context) *crawlOwnership {
    if o, ok := ctx.Value(crawlEvidenceScopeKey{}).(crawlOwnership); ok { return &o }
    return nil
}

// CheckCrawlEvidence preflights every ID before calling the evidence store.
// ReadEvidence repeats the check under the same lock as actual body copying.
func (t *Traffic) CheckCrawlEvidence(ctx context.Context, ids []string) error {
    if t == nil || t.db == nil { return errCrawlReadDenied }
    scope := crawlEvidenceScope(ctx)
    if scope == nil { return errCrawlReadDenied }
    t.wmu.Lock()
    defer t.wmu.Unlock()
    return t.checkEvidenceIDs(ctx, scope, ids)
}

func (t *Traffic) checkEvidenceIDs(ctx context.Context, scope *crawlOwnership, ids []string) error {
    for _, id := range ids {
        if err := ctx.Err(); err != nil { return err }
        if err := t.checkCrawlRead(scope, id, false); err != nil { return errCrawlReadDenied }
    }
    return nil
}
'''
SERVER = r'''package server

import (
    "context"
    "strconv"
    "strings"

    "github.com/Autumn-27/artex/db"
    "github.com/Autumn-27/artex/intercept"
    "github.com/Autumn-27/artex/traffic"
)

// No user-selected task identity is trusted. The record adapter is attached to
// the server's task bundle; manual bind derives its task from the finding row.
func (s *Server) prepareCrawlEvidence(ctx context.Context, taskID string, refs []db.TrafficRef) (context.Context, error) {
    if len(refs) == 0 { return ctx, nil }
    if s == nil || s.m == nil || s.m.traffic == nil { return nil, errCrawlAgentScope }
    if previous := intercept.TrafficTaskIDFromContext(ctx); previous != "" && previous != taskID { return nil, errCrawlAgentScope }
    ctx = intercept.WithTaskContext(ctx, taskID, "evidence", nil)
    scope, err := s.m.resolveAgentTrafficScope(ctx)
    if err != nil { return nil, err }
    ctx, err = traffic.WithCrawlEvidenceScope(ctx, scope)
    if err != nil { return nil, err }
    ids := make([]string, 0, len(refs))
    for _, ref := range refs { ids = append(ids, strings.TrimSpace(ref.TrafficID)) }
    if err := s.m.traffic.CheckCrawlEvidence(ctx, ids); err != nil { return nil, err }
    return ctx, nil
}

type crawlFindingRecorder struct { server *Server; taskID string }

func (r crawlFindingRecorder) Record(ctx context.Context, input db.RecordFindingInput, refs []db.TrafficRef) (*db.RecordedFinding, error) {
    if r.server == nil || input.TaskID <= 0 || strconv.FormatInt(input.TaskID, 10) != r.taskID { return nil, errCrawlAgentScope }
    ctx, err := r.server.prepareCrawlEvidence(ctx, r.taskID, refs)
    if err != nil { return nil, err }
    return r.server.evidenceStore().Record(ctx, input, refs)
}
'''
TEST = r'''package traffic

import (
    "context"
    "net/http"
    "net/url"
    "testing"
)

func TestCrawlEvidenceScopeV63(t *testing.T) {
    tr, err := Open(t.TempDir(), "127.0.0.1:0")
    if err != nil { t.Fatal(err) }; defer tr.Close()
    a := crawlOwnership{TaskID:"13", SessionID:"s1", ProjectID:"p1", AccountTag:"alice", RoleTag:"user", ProxyPort:8081, TargetOrigin:"http://host.docker.internal:5101"}
    b := a; b.TaskID="14"; b.SessionID="s2"; b.AccountTag="admin"; b.RoleTag="admin"; b.ProxyPort=8082
    u, err := url.Parse(a.TargetOrigin+"/profile"); if err != nil { t.Fatal(err) }
    seed := func(o *crawlOwnership, marker string) string {
        t.Helper()
        tr.recordViews(requestView{method:"GET",url:u,proto:"HTTP/1.1",crawlOwner:o}, responseView{status:200,header:http.Header{"Content-Type":{"text/plain"}},body:[]byte(marker)},nil)
        var id string
        if err:=tr.db.QueryRow(`SELECT id FROM exchanges ORDER BY rowid DESC LIMIT 1`).Scan(&id);err!=nil {t.Fatal(err)}
        return id
    }
    own, foreign, legacy := seed(&a,"alice"),seed(&b,"admin"),seed(nil,"legacy")
    aa:=CrawlProofIdentity(a)
    ctx,err:=WithCrawlEvidenceScope(context.Background(),&aa);if err!=nil {t.Fatal(err)}
    standard,err:=WithCrawlEvidenceScope(context.Background(),nil);if err!=nil {t.Fatal(err)}
    check:=func(c context.Context,ids []string,want bool){
        t.Helper();calls:=0
        err:=tr.ReadEvidence(c,ids,func(e EvidenceExchange)error{calls++;return nil})
        if want {if err!=nil||calls!=len(ids){t.Fatal("allowed read failed",err,calls)}} else if err==nil||calls!=0{t.Fatal("partial or foreign evidence copied",err,calls)}
    }
    check(ctx,[]string{own},true)
    check(ctx,[]string{own,foreign},false)
    check(ctx,[]string{legacy},false)
    check(ctx,[]string{"missing"},false)
    check(standard,[]string{legacy},true)
    check(standard,[]string{own},false)
    check(context.Background(),[]string{own,foreign,legacy},true)
    if err:=tr.CheckCrawlEvidence(context.Background(),[]string{own});err==nil{t.Fatal("unscoped preflight allowed")}
    if err:=tr.CheckCrawlEvidence(ctx,[]string{own,foreign});err==nil{t.Fatal("foreign preflight allowed")}
    if ok,err:=tr.ExchangeExists(ctx,foreign);ok||err==nil{t.Fatal("foreign existence disclosed")}
    if ok,err:=tr.ExchangeExists(ctx,own);!ok||err!=nil{t.Fatal("own exchange unavailable",err)}
    aa.SessionID="";if _,err:=WithCrawlEvidenceScope(context.Background(),&aa);err==nil{t.Fatal("invalid identity accepted")}
    t.Log("PASS: same-target evidence isolation, whole-batch denial, standard/managed separation, unscoped preflight denial")
}
'''
NEW = {'traffic/crawl_evidence_scope.go':TRAFFIC,'server/crawl_evidence_scope.go':SERVER,'traffic/crawl_evidence_scope_test.go':TEST}
FILES = ['traffic/evidence.go','server/task_llm.go','server/finding_traffic.go']
def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f'Expected one anchor {a[:120]!r}; got {s.count(a)}')
    return s.replace(a,b,1)
def transform(src):
    out=dict(src)
    n='traffic/evidence.go';s=out[n]
    a='var one int\n\terr := t.db.QueryRowContext(ctx, `SELECT 1 FROM exchanges WHERE id=?`, id).Scan(&one)'
    s=once(s,a,'if scope := crawlEvidenceScope(ctx); scope != nil {\n if err:=ctx.Err();err!=nil{return false,err}; if err:=t.checkCrawlRead(scope,id,false);err!=nil{return false,err};return true,nil\n}\n'+a)
    a='defer t.wmu.Unlock()\n\tfor _, id := range ids {'
    s=once(s,a,'defer t.wmu.Unlock()\n if scope:=crawlEvidenceScope(ctx);scope!=nil {if err:=t.checkEvidenceIDs(ctx,scope,ids);err!=nil{return err}}\n\tfor _, id := range ids {')
    out[n]=s
    n='server/task_llm.go';s=out[n]
    for who in ('wk','pl','main'):
        s=once(s,who+'.SetFindingRecorder(s.evidenceStore())',who+'.SetFindingRecorder(crawlFindingRecorder{server:s,taskID:t.ID})')
    out[n]=s
    n='server/finding_traffic.go';s=out[n]
    a='out, err := s.evidenceStore().Bind(r.Context(), id, body.Refs)'
    s=once(s,a,'''finding, err := s.m.pg.GetFinding(id)
    if err != nil || finding == nil { writeErr(w,404,"finding unavailable");return }
    ctx, err := s.prepareCrawlEvidence(r.Context(),strconv.FormatInt(finding.TaskID,10),body.Refs)
    if err != nil {writeErr(w,403,"traffic unavailable in finding task scope");return}
    out, err := s.evidenceStore().Bind(ctx, id, body.Refs)''')
    out[n]=s
    return {**out,**NEW}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');a=p.parse_args();root=Path.cwd()
    for n in ['go.mod','traffic/crawl_scoped_tools.go','server/crawl_agent_traffic_scope.go','server/crawl_fact_scope.go']:
        if not (root/n).is_file():raise SystemExit('STOP: missing '+n)
    if any((root/n).exists() for n in NEW):raise SystemExit('STOP: new files already exist')
    src={n:(root/n).read_text() for n in FILES};out=transform(src)
    for n,s in out.items():out[n]=subprocess.run(['gofmt'],input=s,text=True,capture_output=True,check=True).stdout
    print('PASS: exact source anchors and Go syntax; runtime unchanged')
    if a.check:return
    backup=Path.home()/'artex-v6-backup'/('v636b1-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    for n in FILES:
        dst=backup/n;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/n,dst)
    try:
        for n,s in out.items():(root/n).write_text(s)
    except Exception:
        for n in FILES:shutil.copy2(backup/n,root/n)
        for n in NEW:(root/n).unlink(missing_ok=True)
        raise
    print('Backup:',backup)
    for n in out:print('Updated:',n)
    print('NOTE: direct bind tool, snapshot reads, archives and HTTP export not yet hardened')
if __name__=='__main__':main()
