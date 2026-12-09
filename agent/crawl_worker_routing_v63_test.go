package agent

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
	for _, c := range []struct{ proxy, session, worker string }{
		{"http://host.docker.internal:8081", "admin-session", "worker-a"},
		{"http://host.docker.internal:8082", "alice-session", "worker-b"},
	} {
		w.SetProxy(native, "/fixture/native-ca.pem")
		w.SetCrawlRuntime(c.proxy, c.session)
		env := map[string]string{}
		for _, kv := range w.crawlBashEnv(c.worker) {
			k, v, ok := strings.Cut(kv, "=")
			if !ok {
				t.Fatal("malformed env")
			}
			if _, exists := env[k]; exists {
				t.Fatal("duplicate env", k)
			}
			env[k] = v
		}
		for _, k := range []string{"HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy", "ARTEX_CRAWL_PROXY"} {
			if env[k] != c.proxy {
				t.Fatalf("%s: wrong %s: %q", c.session, k, env[k])
			}
		}
		for _, k := range []string{"NO_PROXY", "no_proxy"} {
			if v, ok := env[k]; !ok || v != "" {
				t.Fatal("bypass override missing", k)
			}
		}
		if env["ARTEX_CRAWL_SESSION"] != c.session+"-"+c.worker || w.crawlRuntime.SessionID != c.session {
			t.Fatal("wrong browser namespace")
		}
		if _, ok := env["SSL_CERT_FILE"]; ok {
			t.Fatal("native CA override leaked into managed routing")
		}
	}
	t.Log("PASS: separate managed defaults, explicit no-proxy override, browser namespace and standard routing preserved")
}
