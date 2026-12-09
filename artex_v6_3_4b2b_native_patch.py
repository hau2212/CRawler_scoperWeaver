#!/usr/bin/env python3
"""V6.3.4B.2B: opt-in native HTTP proof gate and capture ownership; source patch only."""
import argparse
from pathlib import Path
from datetime import datetime
import shutil
import subprocess

EDITS = {'crawler-poc/proxy/tag_proxy_v4.py': [('import json\n', 'import json\nimport sys\n'),
                                       ('CONFIG_PATH = Path(os.environ["CRAWL_CONFIG"])\n',
                                        'CONFIG_PATH = Path(os.environ["CRAWL_CONFIG"])\n'
                                        '# Source-only opt-in: enable only with the matching native verifier '
                                        'deployed.\n'
                                        'PROOF_ENABLED = os.environ.get("ARTEX_CRAWL_PROOF_ENABLED") == "1"\n'
                                        'if PROOF_ENABLED:\n'
                                        '    sys.path.insert(0, str(Path(__file__).resolve().parent))\n'
                                        '    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / '
                                        '"manager"))\n'
                                        '    from crawl_attestation import HEADER, sign\n'
                                        '    from crawl_key_store import read_key\n'),
                                       ('PROXY_PORT = config["proxy_port"]\n',
                                        'PROXY_PORT = config["proxy_port"]\n'
                                        'PROOF_KEY = read_key(CONFIG_PATH.parent, SESSION_ID) if PROOF_ENABLED else '
                                        'None\n'),
                                       ('    # Internal identity check. Never forward upstream.\n',
                                        '    # Never trust a client-supplied proof or replay bypass.\n'
                                        '    flow.request.headers.pop("X-Artex-Crawl-Proof", None)\n'
                                        '    flow.request.headers.pop("X-ARTEX-Replay-Nonce", None)\n'
                                        '    # Internal identity check. Never forward upstream.\n'),
                                       ('    flow.metadata["project_id"] = PROJECT_ID\n',
                                        '    if PROOF_ENABLED:\n'
                                        '        try:\n'
                                        '            if flow.request.headers.get("Upgrade") or flow.request.trailers:\n'
                                        '                raise ValueError("unsupported managed transport")\n'
                                        '            body = flow.request.raw_content\n'
                                        '            if body is None:\n'
                                        '                raise ValueError("request body unavailable")\n'
                                        '            flow.request.headers[HEADER] = sign(PROOF_KEY, SESSION_ID, '
                                        'flow.request.method, TARGET_URL.rstrip("/"), flow.request.path, body)\n'
                                        '        except (TypeError, ValueError):\n'
                                        '            flow.response = http.Response.make(403, b"Managed request '
                                        'rejected")\n'
                                        '            return\n'
                                        '\n'
                                        '    flow.metadata["project_id"] = PROJECT_ID\n')],
 'server/manager.go': [('m.traffic = tr\n',
                        'm.traffic = tr\n'
                        ' if os.Getenv("ARTEX_CRAWL_PROOF_ENABLED") == "1" { '
                        'tr.SetCrawlProofResolver(crawlNativeProofResolver(dir)) }\n')],
 'traffic/rewrite_flow.go': [('func (s *sink) Request(f *mproxy.Flow) {\n'
                              '\tif s.t == nil || f.Request == nil || f.Request.URL == nil {\n'
                              '\t\treturn\n'
                              '\t}',
                              'func (s *sink) Request(f *mproxy.Flow) {\n'
                              '\tif s.t == nil || f.Request == nil || f.Request.URL == nil {\n'
                              '\t\treturn\n'
                              '\t}\n'
                              ' // Managed capture is observational only; never run rewrite or tamper hooks.\n'
                              ' if authenticatedCrawlOwner(f.Request.Raw()) != nil { return }\n'
                              ' stripCrawlHeader(f.Request.Header, "X-Artex-Crawl-Proof")'),
                             ('if _, bypassed := s.bypass.LoadAndDelete(keyOf(f)); bypassed {\n\t\ts.t.record(f)',
                              'if authenticatedCrawlOwner(f.Request.Raw()) != nil { s.t.record(f); return }\n'
                              ' if _, bypassed := s.bypass.LoadAndDelete(keyOf(f)); bypassed {\n'
                              '\t\ts.t.record(f)'),
                             ('func (s *sink) rewriteStream(f *mproxy.Flow, kind string) (rq requestView, rs '
                              'responseView, lines []rewrite.TraceLine, res rewrite.Result) {',
                              'func (s *sink) rewriteStream(f *mproxy.Flow, kind string) (rq requestView, rs '
                              'responseView, lines []rewrite.TraceLine, res rewrite.Result) {\n'
                              ' if authenticatedCrawlOwner(f.Request.Raw()) != nil {\n'
                              ' rq=flowRequestView(f.Request); if kind=="sse" { rs=flowResponseView(f.Response) }; '
                              'return rq,rs,nil,rewrite.Result{}\n'
                              ' }')],
 'traffic/traffic.go': [('"github.com/Autumn-27/artex/db"',
                         '"github.com/Autumn-27/artex/db"\n "github.com/Autumn-27/artex/internal/crawlproof"'),
                        ('type Traffic struct {',
                         'type Traffic struct {\n'
                         ' crawlProofResolver CrawlProofResolver\n'
                         ' crawlProofVerifier crawlproof.Verifier'),
                        ('p.AddAddon(&sink{t: t})',
                         'p.SetAuthProxy(t.authenticateCrawlRequest)\n p.AddAddon(&sink{t: t})'),
                        ('v.rawHost = raw.Host', 'v.rawHost = raw.Host\n v.crawlOwner = authenticatedCrawlOwner(raw)')]}
NEW = {'server/crawl_native_proof.go': 'package server\n'
                                 '\n'
                                 'import "github.com/Autumn-27/artex/traffic"\n'
                                 '\n'
                                 'func crawlNativeProofResolver(dir string) traffic.CrawlProofResolver {\n'
                                 '    return func(id,origin string)(traffic.CrawlProofIdentity,[]byte,error){\n'
                                 '        binding,session,key,err:=resolveCrawlProofIdentity(dir,id,origin)\n'
                                 '        if err!=nil{return traffic.CrawlProofIdentity{},nil,err}\n'
                                 '        return '
                                 'traffic.CrawlProofIdentity{ProjectID:binding.ProjectID,TaskID:binding.TaskID,SessionID:binding.SessionID,AccountTag:binding.AccountTag,RoleTag:binding.RoleTag,ProxyPort:session.ProxyPort,TargetOrigin:origin},key,nil\n'
                                 '    }\n'
                                 '}\n',
 'traffic/crawl_native_proof.go': 'package traffic\n'
                                  '\n'
                                  'import (\n'
                                  '    "bytes"\n'
                                  '    "context"\n'
                                  '    "errors"\n'
                                  '    "io"\n'
                                  '    "net/http"\n'
                                  '    "strings"\n'
                                  '    "time"\n'
                                  '\n'
                                  '    "github.com/Autumn-27/artex/internal/crawlproof"\n'
                                  ')\n'
                                  '\n'
                                  '// CrawlProofIdentity is resolved only from operator-side session registration.\n'
                                  '// Never construct it from agent tool input or untrusted HTTP tags.\n'
                                  'type CrawlProofIdentity struct {\n'
                                  '    ProjectID, TaskID, SessionID, AccountTag, RoleTag string\n'
                                  '    ProxyPort int\n'
                                  '    TargetOrigin string\n'
                                  '}\n'
                                  '\n'
                                  'type CrawlProofResolver func(sessionID, origin string) (CrawlProofIdentity, []byte, '
                                  'error)\n'
                                  '\n'
                                  'type crawlProofContextKey struct{}\n'
                                  '\n'
                                  'func authenticatedCrawlOwner(r *http.Request) *crawlOwnership {\n'
                                  '    if r == nil { return nil }\n'
                                  '    o, _ := r.Context().Value(crawlProofContextKey{}).(*crawlOwnership)\n'
                                  '    return o\n'
                                  '}\n'
                                  '\n'
                                  '// stripCrawlHeader handles case variants and duplicate fields. No proof is\n'
                                  '// written to the raw capture or sent to a target on the top-level HTTP path.\n'
                                  'func stripCrawlHeader(h http.Header, name string) (string, int) {\n'
                                  '    value, count := "", 0\n'
                                  '    for k, vs := range h {\n'
                                  '        if strings.EqualFold(k, name) {\n'
                                  '            if len(vs)==0 { count++; }\n'
                                  '            for _, v := range vs { count++; value=v }\n'
                                  '            delete(h,k)\n'
                                  '        }\n'
                                  '    }\n'
                                  '    return value,count\n'
                                  '}\n'
                                  '\n'
                                  '// SetCrawlProofResolver must be called before Start. Nil keeps signed ingress\n'
                                  '// disabled. Unsigned legacy traffic stays unowned. One verifier per recorder.\n'
                                  'func (t *Traffic) SetCrawlProofResolver(resolve CrawlProofResolver) {\n'
                                  '    t.crawlProofResolver = resolve\n'
                                  '}\n'
                                  '\n'
                                  '// authenticateCrawlRequest is invoked by go-mitmproxy entry.ServeHTTP before\n'
                                  '// it creates the flow or dials the target. Reject signed requests on any\n'
                                  '// unsupported transport; the library supplies the 407 response on false.\n'
                                  'func (t *Traffic) authenticateCrawlRequest(_ http.ResponseWriter, req '
                                  '*http.Request) (bool,error) {\n'
                                  '    bad := errors.New("invalid managed crawl authentication")\n'
                                  '    proof,n := stripCrawlHeader(req.Header,crawlproof.Header)\n'
                                  '    if n==0 { return true,nil }\n'
                                  '    if n!=1 || t.crawlProofResolver==nil || t.upstream.Load()!=nil || req.URL==nil '
                                  '|| !req.URL.IsAbs() || req.URL.Scheme!="http" || req.URL.User!=nil || '
                                  'req.URL.Opaque!="" || req.URL.Fragment!="" || req.Host!=req.URL.Host || '
                                  'req.Method==http.MethodConnect || req.Header.Get("Upgrade")!="" || '
                                  'len(req.Trailer)!=0 || req.ContentLength>crawlproof.MaxBody {\n'
                                  '        return false,bad\n'
                                  '    }\n'
                                  '    // Reject streaming uploads before verification. Read the exact body bytes\n'
                                  '    // and restore the reader so the native proxy receives the same payload.\n'
                                  '    if len(req.TransferEncoding)!=0 || req.ContentLength<0 { return false,bad }\n'
                                  '    var body []byte\n'
                                  '    if req.Body!=nil {\n'
                                  '        var err error\n'
                                  '        body,err=io.ReadAll(io.LimitReader(req.Body,crawlproof.MaxBody+1))\n'
                                  '        _=req.Body.Close()\n'
                                  '        if err!=nil || len(body)>crawlproof.MaxBody || '
                                  'int64(len(body))!=req.ContentLength || len(req.Trailer)!=0 { return false,bad }\n'
                                  '        req.Body=io.NopCloser(bytes.NewReader(body))\n'
                                  '    } else if req.ContentLength!=0 { return false,bad }\n'
                                  '    origin:=req.URL.Scheme+"://"+req.URL.Host\n'
                                  '    var owner *crawlOwnership\n'
                                  '    '
                                  'session,err:=t.crawlProofVerifier.Verify(proof,crawlproof.Request{Method:req.Method,Origin:origin,URI:req.URL.RequestURI(),Body:body},time.Now(),func(id '
                                  'string,r crawlproof.Request)([]byte,error){\n'
                                  '        identity,key,err:=t.crawlProofResolver(id,r.Origin)\n'
                                  '        if err!=nil || identity.SessionID!=id { return nil,bad }\n'
                                  '        candidate:=crawlOwnership(identity)\n'
                                  '        if err:=candidate.validate(req.URL);err!=nil { return nil,bad }\n'
                                  '        owner=&candidate\n'
                                  '        return key,nil\n'
                                  '    })\n'
                                  '    if err!=nil || owner==nil || owner.SessionID!=session { return false,bad }\n'
                                  '    // Tags are regenerated from the trusted registration, not the request.\n'
                                  '    for _,name:=range []string{"X-Account-Tag","X-Role-Tag",replayNonceHeader} { '
                                  'stripCrawlHeader(req.Header,name) }\n'
                                  '    req.Header.Set("X-Account-Tag",owner.AccountTag)\n'
                                  '    req.Header.Set("X-Role-Tag",owner.RoleTag)\n'
                                  '    '
                                  '*req=*req.WithContext(context.WithValue(req.Context(),crawlProofContextKey{},owner))\n'
                                  '    return true,nil\n'
                                  '}\n',
 'traffic/crawl_native_proof_test.go': 'package traffic\n'
                                       '\n'
                                       'import (\n'
                                       '    "bytes"\n'
                                       '    "crypto/hmac"\n'
                                       '    "crypto/sha256"\n'
                                       '    "encoding/hex"\n'
                                       '    "fmt"\n'
                                       '    "net/http"\n'
                                       '    "net/http/httptest"\n'
                                       '    "strings"\n'
                                       '    "testing"\n'
                                       '    "time"\n'
                                       '\n'
                                       '    "github.com/Autumn-27/artex/internal/crawlproof"\n'
                                       ')\n'
                                       '\n'
                                       'func TestCrawlNativeProofGateV63(t *testing.T) {\n'
                                       '    tr:=&Traffic{}\n'
                                       '    key:=bytes.Repeat([]byte{42},32)\n'
                                       '    origin:="http://host.docker.internal:5101"\n'
                                       '    tr.SetCrawlProofResolver(func(id,o '
                                       'string)(CrawlProofIdentity,[]byte,error){\n'
                                       '        if id!="session-a"||o!=origin{return '
                                       'CrawlProofIdentity{},nil,fmt.Errorf("unknown")}\n'
                                       '        return '
                                       'CrawlProofIdentity{ProjectID:"p1",TaskID:"13",SessionID:id,AccountTag:"alice",RoleTag:"user",ProxyPort:8093,TargetOrigin:o},key,nil\n'
                                       '    })\n'
                                       '    makeRequest:=func(n int)*http.Request{\n'
                                       '        '
                                       'req:=httptest.NewRequest("POST",origin+"/login?x=%2F",strings.NewReader("a=1"))\n'
                                       '        stamp:=fmt.Sprint(time.Now().Unix()); nonce:=fmt.Sprintf("%032x",n)\n'
                                       '        digest:=sha256.Sum256([]byte("a=1"))\n'
                                       '        '
                                       'message:=strings.Join([]string{"ARTEX-CRAWL-V1","session-a",stamp,nonce,"POST",origin,"/login?x=%2F",hex.EncodeToString(digest[:])},"\\n")\n'
                                       '        mac:=hmac.New(sha256.New,key);mac.Write([]byte(message))\n'
                                       '        '
                                       'req.Header.Set(crawlproof.Header,strings.Join([]string{"v1","session-a",stamp,nonce,hex.EncodeToString(mac.Sum(nil))},"."))\n'
                                       '        req.Header.Set("X-Account-Tag","fake")\n'
                                       '        return req\n'
                                       '    }\n'
                                       '    r:=makeRequest(1)\n'
                                       '    proof:=r.Header.Get(crawlproof.Header)\n'
                                       '    ok,err:=tr.authenticateCrawlRequest(nil,r)\n'
                                       '    if '
                                       '!ok||err!=nil||authenticatedCrawlOwner(r)==nil||authenticatedCrawlOwner(r).TaskID!="13"||r.Header.Get(crawlproof.Header)!=""||r.Header.Get("X-Account-Tag")!="alice" '
                                       '{t.Fatal("valid request not attributed",err)}\n'
                                       '    b:=make([]byte,3); if _,err:=r.Body.Read(b);err!=nil||string(b)!="a=1" '
                                       '{t.Fatal("body not restored",err)}\n'
                                       '    deny:=func(req '
                                       '*http.Request){t.Helper();ok,err:=tr.authenticateCrawlRequest(nil,req);if '
                                       'ok||err==nil||req.Header.Get(crawlproof.Header)!=""||authenticatedCrawlOwner(req)!=nil{t.Fatal("invalid '
                                       'request accepted or leaked proof")}}\n'
                                       '    '
                                       'replay:=makeRequest(1);replay.Header.Set(crawlproof.Header,proof);deny(replay)\n'
                                       '    '
                                       'dup:=makeRequest(2);dup.Header["x-artex-crawl-proof"]=[]string{"extra"};deny(dup)\n'
                                       '    '
                                       'large:=makeRequest(3);large.ContentLength=crawlproof.MaxBody+1;deny(large)\n'
                                       '    '
                                       'wrong:=makeRequest(4);wrong.URL.Host="host.docker.internal:5102";wrong.Host=wrong.URL.Host;deny(wrong)\n'
                                       '    '
                                       'chunked:=makeRequest(5);chunked.TransferEncoding=[]string{"chunked"};deny(chunked)\n'
                                       '    '
                                       'upgrade:=makeRequest(6);upgrade.Header.Set("Upgrade","websocket");deny(upgrade)\n'
                                       '    '
                                       'legacy:=httptest.NewRequest("GET",origin+"/profile",nil);legacy.Header.Set("X-Account-Tag","alice")\n'
                                       '    if '
                                       'ok,err:=tr.authenticateCrawlRequest(nil,legacy);!ok||err!=nil||authenticatedCrawlOwner(legacy)!=nil{t.Fatal("legacy '
                                       'ownership regression")}\n'
                                       '    tr.SetCrawlProofResolver(nil);deny(makeRequest(7))\n'
                                       '}\n'}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    root=Path.cwd()
    for name in ('go.mod','internal/crawlproof/proof.go','server/crawl_proof_keys.go','traffic/crawl_ownership_capture.go','crawler-poc/proxy/crawl_attestation.py','crawler-poc/manager/crawl_key_store.py'):
        if not (root/name).is_file(): raise SystemExit('Missing prerequisite: '+name)
    # Verify actual installed dependency, not a guessed hook signature.
    dep=subprocess.run(['go','list','-m','-f','{{.Dir}}','github.com/lqqyt2423/go-mitmproxy'],capture_output=True,text=True,check=True).stdout.strip()
    if not dep: raise SystemExit('Cannot locate pinned proxy module; run go mod download for it')
    dep=Path(dep)/'proxy'
    for file,anchor in [('entry.go','e.proxy.authProxy(res, req)'),('proxy.go','func (proxy *Proxy) SetAuthProxy('),('flow.go','raw:    req,')]:
        if anchor not in (dep/file).read_text(): raise SystemExit('STOP: dependency anchor mismatch '+file)
    outputs={}; originals={}
    for name,edits in EDITS.items():
        path=root/name; s=path.read_text(); originals[name]=path.read_bytes()
        for old,new in edits:
            if s.count(old)!=1: raise SystemExit('STOP: source anchor mismatch '+name+' '+old[:100])
            s=s.replace(old,new,1)
        outputs[name]=s
    for name,s in NEW.items():
        if (root/name).exists(): raise SystemExit('STOP: file exists '+name)
        outputs[name]=s
    for name,s in outputs.items():
        if name.endswith('.go'): outputs[name]=subprocess.run(['gofmt'],input=s,text=True,capture_output=True,check=True).stdout
        else: compile(s,name,'exec')
    print('PASS: dependency/source anchors, Python and Go syntax; runtime unchanged')
    if args.check:return
    backup=root.parent.parent/'artex-v6-backup'/('v634b2b-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    for name in originals:
        dest=backup/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/name,dest)
    written=[]
    try:
        for name,s in outputs.items():
            path=root/name;path.parent.mkdir(parents=True,exist_ok=True)
            with path.open('w' if name in originals else 'x',encoding='utf-8') as f:
                written.append(name);f.write(s)
    except BaseException:
        for name in written:
            if name in originals:(root/name).write_bytes(originals[name])
            else:(root/name).unlink(missing_ok=True)
        raise
    print('PASS: source applied; no runtime activation; signing remains opt-in')
    print('Backup:',backup)
    for name in outputs: print('Updated:',name)
if __name__=='__main__':main()
