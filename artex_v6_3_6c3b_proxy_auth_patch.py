#!/usr/bin/env python3
"""Opt-in per-session proxy client authentication for the authorized HTTP lab.
Source only. Both manager and server must enable proof AND proxy auth together.
Does not isolate same-UID processes or enforce network egress.
"""
import argparse, subprocess, tempfile, shutil, sys, hmac, hashlib, base64, os
from pathlib import Path
from datetime import datetime

AUTH_PY = '''"""Derive a client credential without exposing the request proof key."""
import base64
import hashlib
import hmac
import re

USERNAME = "artex-crawl"
DOMAIN = b"ARTEX-CRAWL-PROXY-AUTH-V1\\n"


def proxy_password(key, session_id):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("invalid proxy credential key")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
        raise ValueError("invalid proxy credential session")
    return hmac.new(key, DOMAIN + session_id.encode("ascii"), hashlib.sha256).hexdigest()


def expected_basic(key, session_id):
    raw = USERNAME + ":" + proxy_password(key, session_id)
    return base64.b64encode(raw.encode("ascii"))


def consume_proxy_auth(headers, expected):
    values = headers.get_all("Proxy-Authorization")
    headers.pop("Proxy-Authorization", None)  # never forward client credential
    if expected is None:
        return True
    if len(values) != 1:
        return False
    scheme, sep, value = values[0].partition(" ")
    return bool(sep and scheme.lower() == "basic" and
                hmac.compare_digest(value.encode("utf-8"), expected))
'''
GO_AUTH = '''package server

import (
    "crypto/hmac"
    "crypto/sha256"
    "encoding/hex"
    "errors"
    "io"
    "os"
    "path/filepath"
)

func crawlProxyPassword(key []byte, session string) (string, error) {
    if len(key) != 32 || !crawlIdentifier.MatchString(session) {
        return "", errors.New("invalid crawl proxy credential")
    }
    mac := hmac.New(sha256.New, key)
    mac.Write([]byte("ARTEX-CRAWL-PROXY-AUTH-V1\\n" + session))
    return hex.EncodeToString(mac.Sum(nil)), nil
}

// Resolve the existing protected proof key only on the control plane.
// The worker receives a distinct derived password, never the proof key.
func loadCrawlProxyPassword(dataDir string, binding *CrawlBinding) (string, error) {
    bad := errors.New("crawl proxy credential unavailable")
    if binding == nil || !crawlIdentifier.MatchString(binding.SessionID) {
        return "", bad
    }
    dir := filepath.Join(dataDir, "crawl-proof-keys")
    path := filepath.Join(dir, binding.SessionID+".key")
    if !crawlPrivateDir(dir) || !crawlPrivateFile(path, 32) { return "", bad }
    f, err := os.Open(path)
    if err != nil { return "", bad }
    defer f.Close()
    key, err := io.ReadAll(io.LimitReader(f, 33))
    if err != nil || len(key) != 32 { return "", bad }
    defer clear(key)
    return crawlProxyPassword(key, binding.SessionID)
}
'''
VECTOR = hmac.new(bytes(range(32)),b'ARTEX-CRAWL-PROXY-AUTH-V1\nsession-a',hashlib.sha256).hexdigest()
GO_TEST = '''package server

import (
    "os"
    "path/filepath"
    "testing"
)

func TestCrawlProxyCredentialV63(t *testing.T) {
    key := make([]byte, 32)
    for i := range key {key[i] = byte(i)}
    a, err := crawlProxyPassword(key, "session-a")
    if err != nil || a != "VECTOR" { t.Fatal("Python/Go credential vector mismatch") }
    b, err := crawlProxyPassword(key, "session-b")
    if err != nil || a == b { t.Fatal("session credential not separated") }
    if _, err := crawlProxyPassword(key[:31], "session-a"); err == nil {t.Fatal("short key accepted")}
    if _, err := crawlProxyPassword(key, "../bad"); err == nil {t.Fatal("invalid session accepted")}
    d := t.TempDir()
    dir := filepath.Join(d,"crawl-proof-keys")
    if err := os.Mkdir(dir,0700); err != nil {t.Fatal(err)}
    binding := &CrawlBinding{SessionID:"session-a"}
    if _,err := loadCrawlProxyPassword(d,binding); err == nil {t.Fatal("missing key accepted")}
    path := filepath.Join(dir,"session-a.key")
    if err := os.WriteFile(path,key,0600); err != nil {t.Fatal(err)}
    if got,err := loadCrawlProxyPassword(d,binding); err != nil || got != a {t.Fatal("valid credential rejected")}
    if err := os.Chmod(path,0644); err != nil {t.Fatal(err)}
    if _,err := loadCrawlProxyPassword(d,binding); err == nil {t.Fatal("unsafe key accepted")}
    t.Log("PASS: derived session credential, Python/Go vector and private key checks")
}
'''.replace('VECTOR',VECTOR)
AGENT_TEST = '''package agent

import (
    "strings"
    "testing"
)

func TestCrawlProxyAuthEnvV63(t *testing.T) {
    w := &Worker{}
    w.SetCrawlRuntime("http://host.docker.internal:8081","session-a")
    w.SetCrawlProxyAuth(strings.Repeat("a",64))
    env := map[string]string{}
    for _,kv := range w.crawlBashEnv("worker-a") { k,v,_ := strings.Cut(kv,"="); env[k]=v }
    if env["ARTEX_CRAWL_PROXY_AUTH_REQUIRED"] != "1" || env["ARTEX_CRAWL_PROXY_PASSWORD"] != strings.Repeat("a",64) {t.Fatal("missing credential config")}
    if env["HTTP_PROXY"] != "http://host.docker.internal:8081" {t.Fatal("credential embedded in default proxy URL")}
    w.SetCrawlProxyAuth("")
    found := false
    for _,kv := range w.crawlBashEnv("worker-a") {if kv == "ARTEX_CRAWL_PROXY_AUTH_REQUIRED=1" {found=true}}
    if !found {t.Fatal("missing credential silently disabled auth")}
    w.SetCrawlRuntime("http://host.docker.internal:8082","session-b")
    for _,kv := range w.crawlBashEnv("worker-b") {if strings.HasPrefix(kv,"ARTEX_CRAWL_PROXY_PASSWORD=") {t.Fatal("old credential retained")}}
}
'''
SHELL = r'''
# Proxy authentication is opt-in on both control plane and Proxy Manager.
if [[ "${ARTEX_CRAWL_PROXY_AUTH_REQUIRED:-0}" == 1 ]]; then
    : "${ARTEX_CRAWL_PROXY_PASSWORD:?Missing assigned proxy credential}"
    if [[ ! "$ARTEX_CRAWL_PROXY_PASSWORD" =~ ^[0-9a-f]{64}$ ]]; then
        echo "Invalid assigned proxy credential" >&2
        exit 1
    fi
    unset PLAYWRIGHT_MCP_PROXY_SERVER PLAYWRIGHT_MCP_PROXY_BYPASS
    export ARTEX_CRAWL_BROWSER_CONFIG="$TMPDIR/proxy-config.json"
    python3 - <<'ARTEX_PROXY_CONFIG_PY' || exit 1
import json, os, tempfile
p = os.environ["ARTEX_CRAWL_BROWSER_CONFIG"]
config = {"browser":{"browserName":"chromium","launchOptions":{
    "headless":True,"proxy":{"server":os.environ["ARTEX_CRAWL_PROXY"],
    "username":"artex-crawl","password":os.environ["ARTEX_CRAWL_PROXY_PASSWORD"],
    "bypass":"<-loopback>"}}}}
fd, tmp = tempfile.mkstemp(prefix="proxy-config-", dir=os.path.dirname(p))
try:
    with os.fdopen(fd,"w") as f:
        json.dump(config,f)
    os.replace(tmp,p)
finally:
    if os.path.exists(tmp): os.unlink(tmp)
ARTEX_PROXY_CONFIG_PY
else
    unset ARTEX_CRAWL_BROWSER_CONFIG
fi
'''
NOTE = '''
When `ARTEX_CRAWL_PROXY_AUTH_REQUIRED=1`, open the assigned session with
`playwright-cli -s="$ARTEX_CRAWL_SESSION" open "$APPROVED_URL" --config="$ARTEX_CRAWL_BROWSER_CONFIG"`.
Use the same session and TMPDIR for subsequent calls. Never print, copy into
facts, or disclose the credential or the private config. Remove that config
when closing your own session. Unauthenticated Bash HTTP requests will get
407; for an explicitly approved read-only curl call use the assigned proxy
and its credential from the environment (do not paste its value into commands).
Do not fall back to another proxy or direct network access. These are cooperative
runtime instructions, not OS-level isolation.
'''

def replace(s, old, new, name):
    if s.count(old)!=1: raise SystemExit('STOP: source anchor mismatch: '+name+' / '+old[:65])
    return s.replace(old,new,1)

def changes(root):
    outputs={}
    def edit(name, pairs):
        s=(root/name).read_text()
        for old,new in pairs: s=replace(s,old,new,name)
        outputs[name]=s
    edit('crawler-poc/proxy/tag_proxy_v4.py',[
      ('if PROOF_ENABLED:\n    sys.path.insert', 'AUTH_ENABLED = os.environ.get("ARTEX_CRAWL_PROXY_AUTH_ENABLED") == "1"\nif AUTH_ENABLED and not PROOF_ENABLED:\n    raise ValueError("Proxy auth requires crawl proof")\nif PROOF_ENABLED:\n    sys.path.insert'),
      ('    from crawl_key_store import read_key\n','    from crawl_key_store import read_key\n    from crawl_proxy_auth import expected_basic, consume_proxy_auth\n'),
      ('PROOF_KEY = read_key(CONFIG_PATH.parent, SESSION_ID) if PROOF_ENABLED else None\n','PROOF_KEY = read_key(CONFIG_PATH.parent, SESSION_ID) if PROOF_ENABLED else None\nEXPECTED_AUTH = expected_basic(PROOF_KEY, SESSION_ID) if AUTH_ENABLED else None\n'),
      ('    # Internal identity check. Never forward upstream.','    # Consume client auth even when authentication is disabled.\n    if PROOF_ENABLED:\n        client_ok = consume_proxy_auth(flow.request.headers, EXPECTED_AUTH)\n    else:\n        flow.request.headers.pop("Proxy-Authorization", None)\n        client_ok = True\n    # Internal identity check. Never forward upstream.'),
      ('    # Validate authorized target\n','    if not client_ok:\n        flow.response = http.Response.make(407, b"Proxy authentication required", {"Proxy-Authenticate": \'Basic realm="ARTEX managed crawl"\', "Cache-Control": "no-store"})\n        return\n\n    # Validate authorized target\n')])
    edit('agent/crawl_env.go',[
      ('\tSessionID string\n','\tSessionID string\n\tProxyAuthRequired bool\n\tProxyPassword string\n'),
      ('func buildCrawlEnv(','''// SetCrawlProxyAuth marks the managed route as requiring authentication even
// when credential lookup fails. The browser setup then refuses to open.
func (w *Worker) SetCrawlProxyAuth(password string) {
    if w.crawlRuntime != nil {
        w.crawlRuntime.ProxyAuthRequired = true
        w.crawlRuntime.ProxyPassword = password
    }
}

func buildCrawlEnv('''),
      ('return append(env,\n\t\t"ARTEX_CRAWL_PROXY="+runtime.ProxyURL,\n\t\t"ARTEX_CRAWL_SESSION="+runtime.SessionID,\n\t)','env = append(env,\n\t\t"ARTEX_CRAWL_PROXY="+runtime.ProxyURL,\n\t\t"ARTEX_CRAWL_SESSION="+runtime.SessionID,\n\t)\n    if runtime.ProxyAuthRequired {\n        env = append(env, "ARTEX_CRAWL_PROXY_AUTH_REQUIRED=1", "ARTEX_CRAWL_PROXY_PASSWORD="+runtime.ProxyPassword)\n    }\n    return env')])
    edit('server/execenv_unix.go', [('"ARTEX_CRAWL_SESSION",','"ARTEX_CRAWL_SESSION",\n    "ARTEX_CRAWL_PROXY_AUTH_REQUIRED",\n    "ARTEX_CRAWL_PROXY_PASSWORD",')])
    edit('server/crawl_runtime.go', [('wk.SetCrawlRuntime(\n\t\tbinding.ProxyURL,\n\t\tbinding.SessionID,\n\t)', '''wk.SetCrawlRuntime(
        binding.ProxyURL,
        binding.SessionID,
    )
    if os.Getenv("ARTEX_CRAWL_PROXY_AUTH_ENABLED") == "1" {
        password := ""
        if os.Getenv("ARTEX_CRAWL_PROOF_ENABLED") == "1" {
            var authErr error
            password, authErr = loadCrawlProxyPassword(s.m.dir, binding)
            if authErr != nil {
                log.Printf("[crawl] task=%s proxy credential unavailable", t.ID)
            }
        }
        wk.SetCrawlProxyAuth(password)
    }''')])
    name='skills/playwright-cli/SKILL.md'
    s=(root/name).read_text(); heading='## ARTEX Browser Runtime Configuration'
    if s.count(heading)!=1: raise SystemExit('STOP: skill heading mismatch')
    before, section=s.split(heading,1)
    a=section.find('```bash\n'); b=section.find('\n```',a+8)
    if a<0 or b<0 or 'chmod 700 -- "$TMPDIR" || exit 1' not in section[a:b]: raise SystemExit('STOP: browser namespace prerequisite missing')
    block=section[a+8:b]+'\n'+SHELL.strip('\n')
    subprocess.run(['bash','-n'],input=block,text=True,check=True)
    outputs[name]=before+heading+section[:a+8]+block+section[b:b+4]+'\n'+NOTE+section[b+4:]
    for name,src in {'crawler-poc/manager/crawl_proxy_auth.py':AUTH_PY,'server/crawl_proxy_auth.go':GO_AUTH,'server/crawl_proxy_auth_test.go':GO_TEST,'agent/crawl_proxy_auth_test.go':AGENT_TEST}.items():
        if (root/name).exists(): raise SystemExit('STOP: new file exists: '+name)
        outputs[name]=src
    for name,src in list(outputs.items()):
        if name.endswith('.go'): outputs[name]=subprocess.run(['gofmt'],input=src,text=True,capture_output=True,check=True).stdout
        elif name.endswith('.py'): compile(src,name,'exec')
    return outputs,block

def selftest(block):
    ns={}; exec(AUTH_PY,ns)
    key=bytes(range(32)); assert ns['proxy_password'](key,'session-a')==VECTOR
    a=ns['expected_basic'](key,'session-a'); b=ns['expected_basic'](key,'session-b'); assert a!=b
    class Headers(dict):
        def get_all(self,k): return self.get(k,[])
    for values,expected,allow in [(['Basic '+a.decode()],a,True),(['Basic '+a.decode()],b,False),([],a,False),(['Basic '+a.decode()]*2,a,False),(['Basic é'],a,False),(['anything'],None,True)]:
        headers=Headers({'Proxy-Authorization':values})
        assert ns['consume_proxy_auth'](headers,expected)==allow and 'Proxy-Authorization' not in headers
    with tempfile.TemporaryDirectory() as tmp:
        e=dict(os.environ,HOME=tmp,ARTEX_CRAWL_PROXY='http://host.docker.internal:8081',ARTEX_CRAWL_SESSION='session-a-worker-a',ARTEX_CRAWL_PROXY_AUTH_REQUIRED='1',ARTEX_CRAWL_PROXY_PASSWORD=VECTOR)
        p=subprocess.run(['bash','-c',block+'\nprintf "%s" "$ARTEX_CRAWL_BROWSER_CONFIG"'],env=e,text=True,capture_output=True)
        assert p.returncode==0,'browser config fixture failed'
        import json
        cfg=Path(p.stdout); assert cfg.stat().st_mode&0o777==0o600
        assert json.loads(cfg.read_text())['browser']['launchOptions']['proxy']['password']==VECTOR
        e['ARTEX_CRAWL_PROXY_PASSWORD']=''
        assert subprocess.run(['bash','-c',block],env=e,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode!=0
    print('PASS: derived credential vector, cross-session/missing/duplicate auth denial, header consumption, private browser config fixture')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');args=p.parse_args()
    root=Path.cwd()
    if not (root/'go.mod').is_file():raise SystemExit('STOP: run from ARTEX repository root')
    outputs,block=changes(root);selftest(block)
    print('PASS: source anchors, Go/Python/Bash syntax; no live changes')
    if args.check:return
    backup=Path.home()/'artex-v6-backup'/('v636c3b-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    originals={name:(root/name).read_bytes() for name in outputs if (root/name).exists()}
    for name in originals:
        dest=backup/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/name,dest)
    written=[]
    try:
        for name,src in outputs.items():
            with (root/name).open('w' if name in originals else 'x',encoding='utf-8') as f:
                written.append(name);f.write(src)
    except BaseException:
        for name in written:
            if name in originals:(root/name).write_bytes(originals[name])
            else:(root/name).unlink(missing_ok=True)
        raise
    for name in outputs:print('Updated:',name)
    print('Backup:',backup)
    print('NOTE: opt-in only; no runtime activation; shared UID, direct network and actual mitmproxy integration not verified')
if __name__=='__main__':main()
