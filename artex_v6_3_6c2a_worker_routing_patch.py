#!/usr/bin/env python3
"""V6.3.6C.2A: default managed Bash routing; not a network security boundary."""
import argparse
from datetime import datetime
from pathlib import Path
import shutil
import subprocess

OLD = '''func (w *Worker) crawlBashEnv(workerSession string) []string {
	base := proxyEnv(w.proxyAddr, w.proxyCACert)

	if w.crawlRuntime == nil {
		return buildCrawlEnv(base, nil)
	}

	runtime := *w.crawlRuntime
	runtime.SessionID += "-" + workerSession

	return buildCrawlEnv(base, &runtime)
}'''
NEW = '''func (w *Worker) crawlBashEnv(workerSession string) []string {
	if w.crawlRuntime == nil {
		return buildCrawlEnv(proxyEnv(w.proxyAddr, w.proxyCACert), nil)
	}

	runtime := *w.crawlRuntime
	runtime.SessionID += "-" + workerSession

	// The managed local HTTP proxy is the default route for Bash subprocesses
	// as well as Playwright. Do not attach the native proxy's pace marker.
	// This is configuration, not enforcement: an executor can override its env.
	base := proxyEnv(runtime.ProxyURL, "")
	base = append(base, "NO_PROXY=", "no_proxy=")
	return buildCrawlEnv(base, &runtime)
}'''
TEST = '''package agent

import (
    "reflect"
    "strings"
    "testing"
)

func TestCrawlWorkerRoutingV63(t *testing.T) {
    const native = "http://127.0.0.1:8788"
    w := &Worker{}
    w.SetProxy(native, "")
    if got, want := w.crawlBashEnv("worker-a"), proxyEnv(native, ""); !reflect.DeepEqual(got, want) {
        t.Fatal("standard routing changed", got, want)
    }
    for _, c := range []struct{proxy, session, worker string}{
        {"http://host.docker.internal:8081", "admin-session", "worker-a"},
        {"http://host.docker.internal:8082", "alice-session", "worker-b"},
    } {
        w.SetProxy(native, "/fixture/native-ca.pem")
        w.SetCrawlRuntime(c.proxy, c.session)
        env := map[string]string{}
        for _, kv := range w.crawlBashEnv(c.worker) {
            k,v,ok := strings.Cut(kv,"=")
            if !ok {t.Fatal("malformed env")}
            if _,exists := env[k]; exists {t.Fatal("duplicate env",k)}
            env[k]=v
        }
        for _, k := range []string{"HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy","ARTEX_CRAWL_PROXY"} {
            if env[k] != c.proxy {t.Fatalf("%s: wrong %s: %q",c.session,k,env[k])}
        }
        for _, k := range []string{"NO_PROXY","no_proxy"} {
            if v,ok:=env[k]; !ok || v!="" {t.Fatal("bypass override missing",k)}
        }
        if env["ARTEX_CRAWL_SESSION"] != c.session+"-"+c.worker || w.crawlRuntime.SessionID != c.session {t.Fatal("wrong browser namespace")}
        if _,ok:=env["SSL_CERT_FILE"];ok {t.Fatal("native CA override leaked into managed routing")}
    }
    t.Log("PASS: separate managed defaults, explicit no-proxy override, browser namespace and standard routing preserved")
}
'''

def transform(src):
    if src.count(OLD) != 1:
        raise SystemExit('STOP: crawlBashEnv source differs; no changes')
    return src.replace(OLD, NEW, 1)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--check',action='store_true')
    args=p.parse_args()
    root=Path.cwd()
    source=root/'agent/crawl_env.go'
    test=root/'agent/crawl_worker_routing_v63_test.go'
    if not (root/'go.mod').is_file() or not source.is_file():
        raise SystemExit('STOP: run from ARTEX root')
    if test.exists():
        raise SystemExit('STOP: test already exists')
    outputs={source:transform(source.read_text()), test:TEST}
    for path,s in outputs.items():
        outputs[path]=subprocess.run(['gofmt'],input=s,text=True,capture_output=True,check=True).stdout
    print('PASS: exact source anchor and Go syntax; no runtime changes')
    if args.check: return
    backup=Path.home()/'artex-v6-backup'/('v636c2a-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup.mkdir(parents=True)
    shutil.copy2(source,backup/source.name)
    for path,s in outputs.items():
        path.write_text(s)
        print('Updated:',path.relative_to(root))
    print('Backup:',backup)
    print('NOTE: default routing only; shared UID, filesystem, proxy authentication and network enforcement unchanged')

if __name__=='__main__':main()
