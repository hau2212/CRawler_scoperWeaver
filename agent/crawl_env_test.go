package agent

import (
	"reflect"
	"testing"
)

func TestCrawlRuntimeEnv(t *testing.T) {
	base := []string{
		"HTTP_PROXY=http://127.0.0.1:8788",
	}

	admin := &Worker{}
	admin.SetCrawlRuntime(
		"http://host.docker.internal:8081",
		"session-admin",
	)

	user := &Worker{}
	user.SetCrawlRuntime(
		"http://host.docker.internal:8082",
		"session-user",
	)

	adminEnv := buildCrawlEnv(base, admin.crawlRuntime)
	userEnv := buildCrawlEnv(base, user.crawlRuntime)

	wantAdmin := []string{
		base[0],
		"ARTEX_CRAWL_PROXY=http://host.docker.internal:8081",
		"ARTEX_CRAWL_SESSION=session-admin",
	}

	wantUser := []string{
		base[0],
		"ARTEX_CRAWL_PROXY=http://host.docker.internal:8082",
		"ARTEX_CRAWL_SESSION=session-user",
	}

	if !reflect.DeepEqual(adminEnv, wantAdmin) {
		t.Fatal("Admin environment mismatch")
	}

	if !reflect.DeepEqual(userEnv, wantUser) {
		t.Fatal("User environment mismatch")
	}

	if len(base) != 1 {
		t.Fatal("Base environment modified")
	}

	if !reflect.DeepEqual(buildCrawlEnv(base, nil), base) {
		t.Fatal("Normal worker environment changed")
	}

	t.Log("PASS: Admin uses proxy 8081")
	t.Log("PASS: User uses proxy 8082")
	t.Log("PASS: Independent crawl configurations")
	t.Log("PASS: Native proxy configuration preserved")
}

func TestCrawlWorkerSessionIsolation(t *testing.T) {
	w := &Worker{}

	const proxy = "http://host.docker.internal:8081"

	w.SetCrawlRuntime(proxy, "session-admin")

	first := w.crawlBashEnv("exp10-worker-i1")
	second := w.crawlBashEnv("exp10-worker-i2")

	expected := func(session string) []string {
		return []string{
			"HTTP_PROXY=" + proxy,
			"HTTPS_PROXY=" + proxy,
			"http_proxy=" + proxy,
			"https_proxy=" + proxy,
			"ALL_PROXY=" + proxy,
			"all_proxy=" + proxy,
			"NODE_USE_ENV_PROXY=1",
			"NO_PROXY=",
			"no_proxy=",
			"ARTEX_CRAWL_PROXY=" + proxy,
			"ARTEX_CRAWL_SESSION=" + session,
		}
	}

	if reflect.DeepEqual(first, second) {
		t.Fatal("Worker sessions are identical")
	}

	if !reflect.DeepEqual(first,
		expected("session-admin-exp10-worker-i1")) {
		t.Fatalf("Unexpected first environment: %v", first)
	}

	if !reflect.DeepEqual(second,
		expected("session-admin-exp10-worker-i2")) {
		t.Fatalf("Unexpected second environment: %v", second)
	}

	if w.crawlRuntime.SessionID != "session-admin" {
		t.Fatal("Original runtime was modified")
	}

	if w.crawlRuntime.ProxyURL != proxy {
		t.Fatal("Original proxy was modified")
	}

	t.Log("PASS: Independent Worker Browser Sessions")
	t.Log("PASS: Managed HTTP/HTTPS proxy routing")
	t.Log("PASS: Same account proxy preserved")
	t.Log("PASS: Original runtime unchanged")
}
