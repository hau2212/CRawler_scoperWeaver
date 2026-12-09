#!/usr/bin/env python3
"""V6.3.6B.6A: exact operator ownership filters for Traffic Page and HAR.
Not an HTTP authorization boundary. Does not activate or migrate runtime.
"""
import argparse, shutil, subprocess, re
from pathlib import Path
from datetime import datetime

FIELDS = [('CrawlProjectID','crawl_project_id'),('CrawlTaskID','crawl_task_id'),('CrawlSessionID','crawl_session_id'),('CrawlAccountTag','crawl_account_tag'),('CrawlRoleTag','crawl_role_tag'),('CrawlTargetOrigin','crawl_target_origin')]
ALL = [*FIELDS,('CrawlProxyPort','crawl_proxy_port'),('CrawlMode','crawl_mode')]
TEST = r'''package traffic

import (
    "encoding/json"
    "net/http"
    "net/url"
    "strings"
    "testing"
)

func TestCrawlOperatorPageHARFiltersV63(t *testing.T) {
    tr,err:=Open(t.TempDir(),"127.0.0.1:0");if err!=nil{t.Fatal(err)};defer tr.Close()
    a:=crawlOwnership{TaskID:"13",SessionID:"s1",ProjectID:"p1",AccountTag:"alice",RoleTag:"user",ProxyPort:8081,TargetOrigin:"http://host.docker.internal:5101"}
    b:=a;b.TaskID="14";b.SessionID="s2";b.AccountTag="admin";b.RoleTag="admin";b.ProxyPort=8082
    seed:=func(path string, owner *crawlOwnership){
        t.Helper();u,err:=url.Parse(a.TargetOrigin+path);if err!=nil{t.Fatal(err)}
        tr.recordViews(requestView{method:"GET",url:u,proto:"HTTP/1.1",crawlOwner:owner},responseView{status:200,header:http.Header{"Content-Type":{"text/plain"}},body:[]byte("fixture "+path)},nil)
    }
    seed("/alice-one",&a);seed("/admin-one",&b);seed("/legacy-one",nil);seed("/alice-two",&a)
    f:=PageQuery{CrawlProjectID:"p1",CrawlTaskID:"13",CrawlSessionID:"s1",CrawlAccountTag:"alice",CrawlRoleTag:"user",CrawlProxyPort:"8081",CrawlTargetOrigin:a.TargetOrigin,CrawlMode:"managed",RespMin:-1,RespMax:-1}
    seen:=map[string]bool{}
    for page:=0;page<2;page++{
        rows,total,err:=tr.Page(f,page,1)
        if err!=nil||total!=2||len(rows)!=1||!strings.Contains(rows[0].URL,"/alice-"){t.Fatal("page scope failed",rows,total,err)}
        seen[rows[0].ID]=true
    }
    if len(seen)!=2{t.Fatal("pagination repeated an exchange")}
    doc,meta,err:=tr.ExportHAR(f,HARExportOptions{})
    if err!=nil||meta.TotalMatched!=2||meta.Exported!=2{t.Fatal("HAR scope failed",meta,err)}
    raw,err:=json.Marshal(doc);if err!=nil{t.Fatal(err)}
    if !strings.Contains(string(raw),"/alice-one")||!strings.Contains(string(raw),"/alice-two")||strings.Contains(string(raw),"/admin-one")||strings.Contains(string(raw),"/legacy-one"){t.Fatal("HAR contains unexpected exchanges")}
    check:=func(filter PageQuery, want int){
        t.Helper();filter.RespMin=-1;filter.RespMax=-1
        rows,total,err:=tr.Page(filter,0,100);if err!=nil||len(rows)!=want||total!=want{t.Fatal("filter mismatch",filter,total,err)}
    }
    check(PageQuery{},4)
    check(PageQuery{CrawlMode:"legacy"},1)
    check(PageQuery{CrawlMode:"managed"},3)
    check(PageQuery{CrawlTaskID:"13",CrawlSessionID:"s2"},0)
    check(PageQuery{CrawlAccountTag:"%"},0)
    check(PageQuery{CrawlProxyPort:"bad"},0)
    check(PageQuery{CrawlMode:"unknown"},0)
    check(PageQuery{CrawlMode:"legacy",CrawlTaskID:"13"},0)
    t.Log("PASS: exact ownership filters, pagination before LIMIT, scoped HAR, legacy compatibility")
}
'''
NEW='traffic/crawl_operator_page_har_test.go'

def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f'expected one source anchor, got {s.count(a)}: {a[:100]!r}')
    return s.replace(a,b,1)

def transform(traffic, har):
    a='type PageQuery struct {\n'
    traffic=once(traffic,a,a+''.join('\t'+field+' string\n' for field,_ in ALL))
    a='\tif h := strings.TrimSpace(f.Host); h != "" {\n'
    block='''    // Operator-selected exact filters, not an authorization decision.
    // Every predicate is applied before COUNT, LIMIT and HAR selection.
    switch f.CrawlMode {
    case "", "all":
    case "managed":
        add("crawl_task_id IS NOT NULL")
    case "legacy":
        pred,args:=crawlReadFilter(&crawlOwnership{})
        add(pred,args...)
    default:
        add("1=0")
    }
'''
    for field,col in FIELDS:
        block+=f'    if f.{field}!="" {{add("{col}=?",f.{field})}}\n'
    block+='''    if f.CrawlProxyPort!="" {
        port,err:=strconv.Atoi(f.CrawlProxyPort)
        if err!=nil||port<8081||port>8180||strconv.Itoa(port)!=f.CrawlProxyPort {add("1=0")} else {add("crawl_proxy_port=?",port)}
    }
'''
    traffic=once(traffic,a,block+a)
    a='\treturn traffic.PageQuery{\n'
    har=once(har,a,a+''.join(f'\t{field}: q.Get("{col}"),\n' for field,col in ALL))
    return {'traffic/traffic.go':traffic,'server/traffic_har.go':har,NEW:TEST}

def check_wiring(root):
    # Check the actual repository, not merely comments about shared filters.
    s=(root/'server/server.go').read_text()
    m=re.search(r'(?ms)^func \(s \*Server\) getTraffic\(.*?^}',s)
    if not m or 'parseTrafficPageQuery(' not in m.group(0):
        raise SystemExit('STOP: getTraffic does not use shared parser; provide that function before applying')
    s=(root/'traffic/har.go').read_text()
    if not re.search(r'\.pageWhere\s*\(',s):
        raise SystemExit('STOP: HAR shared pageWhere call not found; inspect traffic/har.go')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');a=p.parse_args();r=Path.cwd()
    for n in ('go.mod','traffic/crawl_bulk_delete_guard.go','traffic/crawl_scoped_tools.go','server/traffic_har.go'):
        if not (r/n).is_file():raise SystemExit('STOP: missing prerequisite '+n)
    if (r/NEW).exists():raise SystemExit('STOP: test already exists; no change made')
    check_wiring(r)
    out=transform((r/'traffic/traffic.go').read_text(),(r/'server/traffic_har.go').read_text())
    for n,s in out.items():out[n]=subprocess.run(['gofmt'],input=s,text=True,capture_output=True,check=True).stdout
    print('PASS: anchors, shared filter wiring checks and Go syntax; runtime unchanged')
    if a.check:return
    backup=Path.home()/'artex-v6-backup'/('v636b6a-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup.mkdir(parents=True)
    for n in out:
        if (r/n).exists():
            dest=backup/n;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(r/n,dest)
    for n,s in out.items():(r/n).write_text(s);print('Updated:',n)
    print('Backup:',backup)
    print('NOTE: operator filters only, not HTTP authentication/authorization or worker isolation')
if __name__=='__main__':main()
