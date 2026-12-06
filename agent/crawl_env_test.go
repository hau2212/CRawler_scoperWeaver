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

	w.SetCrawlRuntime(
		"http://host.docker.internal:8081",
		"session-admin",
	)

	first := w.crawlBashEnv("exp10-worker-i1")
	second := w.crawlBashEnv("exp10-worker-i2")

	if reflect.DeepEqual(first, second) {
		t.Fatal("Worker sessions are identical")
	}

	wantFirst := []string{
		"ARTEX_CRAWL_PROXY=http://host.docker.internal:8081",
		"ARTEX_CRAWL_SESSION=session-admin-exp10-worker-i1",
	}

	wantSecond := []string{
		"ARTEX_CRAWL_PROXY=http://host.docker.internal:8081",
		"ARTEX_CRAWL_SESSION=session-admin-exp10-worker-i2",
	}

	if !reflect.DeepEqual(first, wantFirst) {
		t.Fatalf("Unexpected first environment: %v", first)
	}

	if !reflect.DeepEqual(second, wantSecond) {
		t.Fatalf("Unexpected second environment: %v", second)
	}

	if w.crawlRuntime.SessionID != "session-admin" {
		t.Fatal("Original runtime was modified")
	}

	t.Log("PASS: Independent Worker Browser Sessions")
	t.Log("PASS: Same account proxy preserved")
	t.Log("PASS: Original runtime unchanged")
}
