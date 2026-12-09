#!/usr/bin/env python3
"""V6.3.7A: expose stored ownership in operator Traffic Page DTO.
No authorization change, migration, or live runtime access. Search/tool payloads stay unchanged.
"""
import argparse
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

FIELDS = [
    ('CrawlProjectID', 'crawl_project_id', 'string', "''"),
    ('CrawlTaskID', 'crawl_task_id', 'string', "''"),
    ('CrawlSessionID', 'crawl_session_id', 'string', "''"),
    ('CrawlAccountTag', 'crawl_account_tag', 'string', "''"),
    ('CrawlRoleTag', 'crawl_role_tag', 'string', "''"),
    ('CrawlProxyPort', 'crawl_proxy_port', 'int', '0'),
    ('CrawlTargetOrigin', 'crawl_target_origin', 'string', "''"),
]
TRAFFIC = 'traffic/traffic.go'
DTO = 'server/dto.go'
PAGE_TEST = 'traffic/crawl_page_metadata_v63_test.go'
DTO_TEST = 'server/crawl_traffic_dto_v63_test.go'


def once(s, a, b):
    if s.count(a) != 1:
        raise ValueError(f'expected one anchor, got {s.count(a)}: {a[:130]}')
    return s.replace(a, b, 1)


def fields():
    return ''.join(f'\t{field} {typ} `json:"{col},omitempty"`\n' for field, col, typ, _ in FIELDS)


def transform(src):
    a, b = src[TRAFFIC], src[DTO]
    for n, c, _, _ in FIELDS:
        if c not in a or n not in a:
            raise ValueError('Ownership filters not found: '+c)
    a = once(a, 'type ExchangeMeta struct {\n', 'type ExchangeMeta struct {\n'+fields())
    # Only Page: the operator path. Do not change agent Search/Query payloads.
    m = re.search(r'(?ms)^func \(t \*Traffic\) Page\(f PageQuery, page, size int\).*?^}', a)
    if not m:
        raise ValueError('Page source anchor missing')
    page = m.group(0)
    cols = ''.join(f',COALESCE({c},{zero})' for _, c, _, zero in FIELDS)
    page = once(page, '+ rewrittenExistsSQL + ` FROM exchanges`', '+ rewrittenExistsSQL + `'+cols+' FROM exchanges`')
    page = once(page, '&m.Path, &m.Rewritten); err != nil {', '&m.Path, &m.Rewritten'+''.join(', &m.'+n for n,_,_,_ in FIELDS)+'); err != nil {')
    a = a[:m.start()]+page+a[m.end():]
    b = once(b, 'type TrafficExchangeDTO struct {\n', 'type TrafficExchangeDTO struct {\n'+fields())
    b = once(b, 'out = append(out, TrafficExchangeDTO{\n', 'out = append(out, TrafficExchangeDTO{\n'+''.join(f'\t\t\t{n}: e.{n},\n' for n,_,_,_ in FIELDS))
    return {TRAFFIC:a, DTO:b, PAGE_TEST:PAGE_SRC, DTO_TEST:DTO_SRC}


PAGE_SRC = '''package traffic

import (
    "net/http"
    "net/url"
    "testing"
)

func TestCrawlPageOwnershipMetadataV63(t *testing.T) {
    tr,err:=Open(t.TempDir(),"127.0.0.1:0")
    if err!=nil {t.Fatal(err)}
    defer tr.Close()
    a:=crawlOwnership{ProjectID:"p1",TaskID:"13",SessionID:"s1",AccountTag:"alice",RoleTag:"user",ProxyPort:8081,TargetOrigin:"http://host.docker.internal:5101"}
    b:=a;b.TaskID="14";b.SessionID="s2";b.AccountTag="admin";b.RoleTag="admin";b.ProxyPort=8082
    seed:=func(path string,o *crawlOwnership) {
        t.Helper();u,err:=url.Parse(a.TargetOrigin+path);if err!=nil {t.Fatal(err)}
        tr.recordViews(requestView{method:"GET",url:u,proto:"HTTP/1.1",crawlOwner:o,header:http.Header{"X-Account-Tag":{"untrusted"}}},responseView{status:200,header:http.Header{"Content-Type":{"text/plain"}},body:[]byte("fixture")},nil)
    }
    seed("/alice",&a);seed("/admin",&b);seed("/legacy",nil)
    rows,total,err:=tr.Page(PageQuery{RespMin:-1,RespMax:-1},0,100)
    if err!=nil||total!=3||len(rows)!=3 {t.Fatal("page failed",total,err)}
    expected:=map[string]crawlOwnership{a.TargetOrigin+"/alice":a,a.TargetOrigin+"/admin":b,a.TargetOrigin+"/legacy":{}}
    for _,r:=range rows {
        want,ok:=expected[r.URL]
        got:=crawlOwnership{ProjectID:r.CrawlProjectID,TaskID:r.CrawlTaskID,SessionID:r.CrawlSessionID,AccountTag:r.CrawlAccountTag,RoleTag:r.CrawlRoleTag,ProxyPort:r.CrawlProxyPort,TargetOrigin:r.CrawlTargetOrigin}
        if !ok||got!=want {t.Fatalf("wrong metadata for %s: %+v",r.URL,got)}
        delete(expected,r.URL)
    }
    if len(expected)!=0 {t.Fatal("missing page rows")}
    rows,total,err=tr.Page(PageQuery{CrawlTaskID:"13",RespMin:-1,RespMax:-1},0,1)
    if err!=nil||total!=1||len(rows)!=1||rows[0].CrawlSessionID!="s1" {t.Fatal("filtered page metadata failed",total,err)}
    t.Log("PASS: authoritative seven-field ownership on Page, legacy has no owner, filtered rows retain metadata")
}
'''
DTO_SRC = '''package server

import (
    "encoding/json"
    "testing"
    "github.com/Autumn-27/artex/traffic"
)

func TestCrawlTrafficDTOOwnershipV63(t *testing.T) {
    rows:=trafficDTOs([]traffic.ExchangeMeta{
        {ID:"managed",CrawlProjectID:"p1",CrawlTaskID:"13",CrawlSessionID:"s1",CrawlAccountTag:"alice",CrawlRoleTag:"user",CrawlProxyPort:8081,CrawlTargetOrigin:"http://host.docker.internal:5101"},
        {ID:"legacy"},
    })
    raw,err:=json.Marshal(rows);if err!=nil {t.Fatal(err)}
    var out []map[string]any
    if err:=json.Unmarshal(raw,&out);err!=nil {t.Fatal(err)}
    if len(out)!=2 {t.Fatal("unexpected row count")}
    want:=map[string]any{"crawl_project_id":"p1","crawl_task_id":"13","crawl_session_id":"s1","crawl_account_tag":"alice","crawl_role_tag":"user","crawl_proxy_port":float64(8081),"crawl_target_origin":"http://host.docker.internal:5101"}
    for key,value:=range want {
        if out[0][key]!=value {t.Fatalf("DTO mismatch: %s",key)}
        if _,ok:=out[1][key];ok {t.Fatalf("legacy row has ownership: %s",key)}
    }
    if out[0]["id"]!="managed"||out[1]["id"]!="legacy" {t.Fatal("legacy DTO fields changed")}
    t.Log("PASS: operator JSON metadata and legacy compatibility")
}
'''


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--check',action='store_true');args=ap.parse_args()
    root=Path.cwd()
    for n in ('go.mod',TRAFFIC,DTO,'traffic/crawl_operator_page_har_test.go'):
        if not (root/n).is_file(): raise SystemExit('STOP: missing '+n)
    for n in (PAGE_TEST,DTO_TEST):
        if (root/n).exists(): raise SystemExit('STOP: test already exists '+n)
    try:
        out=transform({n:(root/n).read_text() for n in (TRAFFIC,DTO)})
        out={n:subprocess.run(['gofmt'],input=s,text=True,check=True,capture_output=True).stdout for n,s in out.items()}
    except (ValueError,subprocess.CalledProcessError) as exc:
        raise SystemExit('STOP: '+str(exc))
    print('PASS: source anchors and Go syntax; no runtime changes')
    if args.check: return
    backup=Path.home()/'artex-v6-backup'/datetime.now().strftime('v637a-%Y%m%d-%H%M%S-%f')
    for n in (TRAFFIC,DTO):
        dest=backup/n;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/n,dest)
    try:
        for n,s in out.items(): (root/n).write_text(s)
    except Exception:
        for n in (TRAFFIC,DTO): shutil.copy2(backup/n,root/n)
        for n in (PAGE_TEST,DTO_TEST): (root/n).unlink(missing_ok=True)
        raise
    for n in out: print('Updated:',n)
    print('Backup:',backup)
    print('NOTE: Page DTO only; no frontend change, no authorization or runtime activation')

if __name__=='__main__':main()
