//go:build unix

package server

import "testing"

func TestCrawlExecutorEnv(t *testing.T) {
	input := []string{
		"ARTEX_CRAWL_PROXY=http://host.docker.internal:8081",
		"ARTEX_CRAWL_SESSION=session-admin",
		"TEST_PRIVATE_SECRET=not-a-real-secret",
	}

	output := executorEnv(input, nil)

	if len(output) != 2 {
		t.Fatalf("expected 2 variables, got %d", len(output))
	}

	if output[0] != input[0] {
		t.Fatal("Crawl proxy was removed")
	}

	if output[1] != input[1] {
		t.Fatal("Crawl session was removed")
	}

	t.Log("PASS: Crawl proxy preserved")
	t.Log("PASS: Crawl session preserved")
	t.Log("PASS: Unknown secret variable removed")
}
