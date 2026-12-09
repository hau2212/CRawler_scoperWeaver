#!/usr/bin/env python3
"""V6.3.6B.4: enforce trusted task context and source ownership for direct agent evidence binding."""
import argparse, re, shutil, subprocess
from datetime import datetime
from pathlib import Path

FILE = 'server/finding_workflow.go'
TEST = 'server/crawl_direct_bind_test.go'
TEST_GO = '''package server

import (
    "context"
    "encoding/json"
    "testing"
    "github.com/Autumn-27/artex/agent"
    "github.com/Autumn-27/artex/intercept"
)

// Exercise the real tool entry point without a database: invalid context must
// be rejected before touching any server state, even when settings are absent.
func TestCrawlDirectBindContextV63(t *testing.T) {
    base := context.Background()
    mismatch := intercept.WithTaskContext(agent.WithRunInfo(base, agent.RunInfo{TaskID: 14}), "13", "worker", nil)
    for name, ctx := range map[string]context.Context{
        "missing": base,
        "mismatch": mismatch,
        "noncanonical": intercept.WithTaskContext(base, "013", "worker", nil),
    } {
        t.Run(name, func(t *testing.T) {
            s := &Server{}
            result, err := s.toolBindFindingTraffic().Call(ctx, json.RawMessage(`{"finding_id":"1","traffic_refs":[{"traffic_id":"foreign"}]}`), nil)
            if err != nil || !result.IsError { t.Fatalf("expected fail-closed result: %v %v", result, err) }
        })
    }
}
'''

def once(s, old, new):
    if s.count(old) != 1:
        raise ValueError('expected exactly one source anchor: '+repr(old[:120]))
    return s.replace(old,new,1)

def transform(s):
    # Limit changes to this one tool, retaining unrelated finding workflows.
    start = s.index('func (s *Server) toolBindFindingTraffic() actool.CoreTool {')
    end = re.search(r'(?m)^}', s[start:])
    if end is None: raise ValueError('missing function end')
    end = start + end.end()
    body = s[start:end]
    a = 'func(ctx context.Context, raw json.RawMessage) (actool.Result, error) {'
    body = once(body, a, a + '''
            taskID, scopeErr := crawlTrafficTaskID(ctx)
            if scopeErr != nil || s == nil || s.m == nil || s.m.pg == nil {
                return actool.Errorf("evidence unavailable in task scope"), nil
            }
''')
    # Use the strict snapshot context (exact finding task, no inherited or global
    # access), rather than the legacy optional context check alone.
    body = re.sub(r'if err := s\.agentFindingTrafficAccess\(ctx, id, true\); err != nil \{\s*return actool\.Errorf\(err\.Error\(\)\), nil\s*\}', '''scopedCtx, err := s.crawlSnapshotReadContext(ctx, id)
            if err != nil { return actool.Errorf("evidence unavailable in task scope"), nil }
            ctx = scopedCtx''', body, count=1)
    if 's.agentFindingTrafficAccess(ctx, id, true)' in body or 'scopedCtx, err := s.crawlSnapshotReadContext(ctx, id)' not in body:
        raise ValueError('legacy authorization anchor missing')
    a = 'list, err := s.evidenceStore().Bind(ctx, id, args.Refs)'
    body = once(body, a, '''// Validate every existing reference before adding new evidence.
            existing, err := s.m.pg.GetFindingTraffic(ctx, id)
            if err != nil || existing == nil || s.checkCrawlSnapshotRead(ctx, id, existing.Bindings) != nil {
                return actool.Errorf("evidence unavailable in task scope"), nil
            }
            ctx, err = s.prepareCrawlEvidence(ctx, taskID, args.Refs)
            if err != nil { return actool.Errorf("traffic unavailable in finding task scope"), nil }
            list, err := s.evidenceStore().Bind(ctx, id, args.Refs)''')
    body = once(body, 'return jsonResult(trafficSummary(list))', '''// The returned list may have changed concurrently; never expose an
            // unchecked snapshot. This is an output guard, not a DB rollback.
            if list == nil || s.checkCrawlSnapshotRead(ctx, id, list.Bindings) != nil {
                return actool.Errorf("evidence unavailable in task scope"), nil
            }
            return jsonResult(trafficSummary(list))''')
    return s[:start]+body+s[end:]

def fmt(s):
    return subprocess.run(['gofmt'],input=s,text=True,check=True,capture_output=True).stdout

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');a=p.parse_args()
    root=Path.cwd()
    for name in ['go.mod','server/crawl_snapshot_scope.go','server/crawl_evidence_scope.go','server/crawl_agent_traffic_scope.go',FILE]:
        if not (root/name).is_file(): raise SystemExit('missing prerequisite: '+name)
    if (root/TEST).exists(): raise SystemExit('test already exists; no files changed')
    updated=fmt(transform((root/FILE).read_text()));test=fmt(TEST_GO)
    print('PASS: exact source anchors and Go syntax; runtime unchanged')
    if a.check: return
    backup=Path.home()/'artex-v6-backup'/('v636b4-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup.mkdir(parents=True);shutil.copy2(root/FILE,backup/Path(FILE).name)
    (root/FILE).write_text(updated);(root/TEST).write_text(test)
    print('Backup:',backup);print('Updated:',FILE);print('Created:',TEST)
    print('NOTE: direct agent bind only; operator HTTP, archive lifecycle and other report paths not covered')

if __name__=='__main__': main()
