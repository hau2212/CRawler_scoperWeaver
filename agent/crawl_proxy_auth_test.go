package agent

import (
	"strings"
	"testing"
)

func TestCrawlProxyAuthEnvV63(t *testing.T) {
	w := &Worker{}
	w.SetCrawlRuntime("http://host.docker.internal:8081", "session-a")
	w.SetCrawlProxyAuth(strings.Repeat("a", 64))
	env := map[string]string{}
	for _, kv := range w.crawlBashEnv("worker-a") {
		k, v, _ := strings.Cut(kv, "=")
		env[k] = v
	}
	if env["ARTEX_CRAWL_PROXY_AUTH_REQUIRED"] != "1" || env["ARTEX_CRAWL_PROXY_PASSWORD"] != strings.Repeat("a", 64) {
		t.Fatal("missing credential config")
	}
	if env["HTTP_PROXY"] != "http://host.docker.internal:8081" {
		t.Fatal("credential embedded in default proxy URL")
	}
	w.SetCrawlProxyAuth("")
	found := false
	for _, kv := range w.crawlBashEnv("worker-a") {
		if kv == "ARTEX_CRAWL_PROXY_AUTH_REQUIRED=1" {
			found = true
		}
	}
	if !found {
		t.Fatal("missing credential silently disabled auth")
	}
	w.SetCrawlRuntime("http://host.docker.internal:8082", "session-b")
	for _, kv := range w.crawlBashEnv("worker-b") {
		if strings.HasPrefix(kv, "ARTEX_CRAWL_PROXY_PASSWORD=") {
			t.Fatal("old credential retained")
		}
	}
}
