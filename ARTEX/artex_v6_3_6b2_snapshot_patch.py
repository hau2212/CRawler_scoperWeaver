#!/usr/bin/env python3
"""V6.3.6B.2A: fail-closed agent snapshot reads; no runtime data changes."""
from pathlib import Path
from datetime import datetime
import argparse, shutil, subprocess

HELPER=r'''package server

import (
    "context"
    "strconv"
    "strings"

    "github.com/Autumn-27/artex/db"
    "github.com/Autumn-27/artex/traffic"
)

// Snapshot ownership is not yet stored independently of the live exchange.
// Until it is, missing live provenance must deny an agent read, not fall back
// to the finding's host or to client-provided identifiers.
func (s *Server) crawlSnapshotReadContext(ctx context.Context, findingID int64) (context.Context, error) {
    if s == nil || s.m == nil || s.m.pg == nil || s.m.traffic == nil || findingID <= 0 { return nil, errCrawlAgentScope }
    taskID, err := crawlTrafficTaskID(ctx)
    if err != nil { return nil, errCrawlAgentScope }
    f, err := s.m.pg.GetFinding(findingID)
    if err != nil || f == nil || !crawlSnapshotTaskMatches(taskID, f.TaskID) { return nil, errCrawlAgentScope }
    scope, err := s.m.resolveAgentTrafficScope(ctx)
    if err != nil { return nil, errCrawlAgentScope }
    return traffic.WithCrawlEvidenceScope(ctx, scope)
}

func crawlSnapshotTaskMatches(taskID string, owner *int64) bool {
    return owner != nil && *owner > 0 && taskID == strconv.FormatInt(*owner, 10)
}

func crawlSnapshotSourceIDs(findingID int64, bindings []db.FindingTrafficBinding) ([]string, error) {
    if findingID <= 0 { return nil, errCrawlAgentScope }
    ids := make([]string, 0, len(bindings))
    for _, b := range bindings {
        id := b.Snapshot.SourceTrafficID
        if b.FindingID != findingID || b.ID <= 0 || b.SnapshotID == "" || b.Snapshot.ID != b.SnapshotID || strings.TrimSpace(id) == "" || strings.TrimSpace(id) != id { return nil, errCrawlAgentScope }
        ids = append(ids, id)
    }
    return ids, nil
}

func (s *Server) checkCrawlSnapshotRead(ctx context.Context, findingID int64, bindings []db.FindingTrafficBinding) error {
    ids, err := crawlSnapshotSourceIDs(findingID, bindings)
    if err != nil { return errCrawlAgentScope }
    if err := s.m.traffic.CheckCrawlEvidence(ctx, ids); err != nil { return errCrawlAgentScope }
    return nil
}
'''
TEST=r'''package server

import (
    "testing"
    "github.com/Autumn-27/artex/db"
)

func TestCrawlSnapshotIdentityV63(t *testing.T) {
    owner:=int64(13); zero:=int64(0)
    if !crawlSnapshotTaskMatches("13", &owner) || crawlSnapshotTaskMatches("14", &owner) || crawlSnapshotTaskMatches("013", &owner) || crawlSnapshotTaskMatches("13", nil) || crawlSnapshotTaskMatches("0", &zero) { t.Fatal("invalid task ownership decision") }
    a:=db.FindingTrafficBinding{ID:1,FindingID:10,SnapshotID:"s1",Snapshot:db.TrafficEvidenceSnapshot{ID:"s1",SourceTrafficID:"traffic-a"}}
    b:=a; b.ID=2; b.SnapshotID="s2"; b.Snapshot.ID="s2"; b.Snapshot.SourceTrafficID="traffic-b"
    if ids,err:=crawlSnapshotSourceIDs(10,[]db.FindingTrafficBinding{a,b});err!=nil||len(ids)!=2||ids[0]!="traffic-a"||ids[1]!="traffic-b" {t.Fatal("valid source IDs rejected",ids,err)}
    if ids,err:=crawlSnapshotSourceIDs(10,nil);err!=nil||len(ids)!=0 {t.Fatal("empty evidence rejected",err)}
    for name, mutate:=range map[string]func(*db.FindingTrafficBinding){
       "foreign finding":func(b *db.FindingTrafficBinding){b.FindingID=11},
       "invalid binding":func(b *db.FindingTrafficBinding){b.ID=0},
       "missing snapshot":func(b *db.FindingTrafficBinding){b.SnapshotID=""},
       "mismatched snapshot":func(b *db.FindingTrafficBinding){b.Snapshot.ID="other"},
       "missing source":func(b *db.FindingTrafficBinding){b.Snapshot.SourceTrafficID=""},
       "invalid source":func(b *db.FindingTrafficBinding){b.Snapshot.SourceTrafficID=" traffic-b "},
    } {t.Run(name,func(t *testing.T){bad:=b;mutate(&bad);if ids,err:=crawlSnapshotSourceIDs(10,[]db.FindingTrafficBinding{a,bad});err==nil||ids!=nil {t.Fatal("invalid batch accepted",ids,err)}})}
    t.Log("PASS: exact finding task ownership and whole-batch snapshot reference validation")
}
'''
NEW={'server/crawl_snapshot_scope.go':HELPER,'server/crawl_snapshot_scope_test.go':TEST}
FILE='server/finding_traffic.go'
def once(s,a,b):
    if s.count(a)!=1: raise ValueError('expected one anchor: '+repr(a[:160])+' got '+str(s.count(a)))
    return s.replace(a,b,1)
def transform(s):
    prefix,sep,tool=s.partition('func (s *Server) toolGetFindingTraffic() actool.CoreTool {')
    if not sep:raise ValueError('missing evidence read tool')
    a='if len(a.BindingID) == 0 {'
    tool=once(tool,a,'''scopedCtx, err := s.crawlSnapshotReadContext(ctx, id)
            if err != nil { return actool.Errorf("evidence unavailable in task scope"), nil }
            ctx = scopedCtx
            '''+a)
    tool=once(tool,'return jsonResult(trafficSummary(list))','''if list == nil || s.checkCrawlSnapshotRead(ctx, id, list.Bindings) != nil { return actool.Errorf("evidence unavailable in task scope"), nil }
                return jsonResult(trafficSummary(list))''')
    tool=once(tool,'err := store.WithBinding(ctx, id, bid, func(b db.FindingTrafficBinding) error {','''err = store.WithBinding(ctx, id, bid, func(b db.FindingTrafficBinding) error {
                if b.ID != bid || s.checkCrawlSnapshotRead(ctx, id, []db.FindingTrafficBinding{b}) != nil { return errCrawlAgentScope }''')
    return prefix+sep+tool

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check',action='store_true');args=parser.parse_args();root=Path.cwd()
    for p in ['go.mod','server/crawl_evidence_scope.go','server/crawl_agent_traffic_scope.go','traffic/crawl_evidence_scope.go']:
        if not (root/p).is_file():raise SystemExit('STOP: missing '+p)
    if any((root/n).exists() for n in NEW):raise SystemExit('STOP: new files already exist')
    src=(root/FILE).read_text()
    if 'strconv.FormatInt(*finding.TaskID, 10)' not in src:raise SystemExit('STOP: apply TaskID hotfix first')
    out={FILE:transform(src),**NEW}
    for n,s in out.items():out[n]=subprocess.run(['gofmt'],input=s,text=True,capture_output=True,check=True).stdout
    print('PASS: source anchors and Go syntax; no runtime changes')
    if args.check:return
    backup=Path.home()/'artex-v6-backup'/('v636b2a-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    target=backup/FILE;target.parent.mkdir(parents=True);shutil.copy2(root/FILE,target)
    try:
        for n,s in out.items():(root/n).write_text(s)
    except Exception:
        shutil.copy2(target,root/FILE)
        for n in NEW:(root/n).unlink(missing_ok=True)
        raise
    print('Backup:',backup)
    for n in out:print('Updated:',n)
    print('NOTE: only get_finding_traffic read path; direct bind, operator HTTP, archive and durable snapshot provenance not yet covered')
if __name__=='__main__':main()
