package server

import (
	"os"
	"sync"
	"sync/atomic"
	"testing"
)

func TestCrawlSessionReservation(t *testing.T) {
	dir := t.TempDir()

	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}

	var success atomic.Int32
	var wg sync.WaitGroup

	for i := 0; i < 20; i++ {
		wg.Add(1)

		go func() {
			defer wg.Done()

			if reserveCrawlSession(
				dir, "session-admin",
			) == nil {
				success.Add(1)
			}
		}()
	}

	wg.Wait()

	if success.Load() != 1 {
		t.Fatalf(
			"expected one reservation, got %d",
			success.Load(),
		)
	}

	if err := reserveCrawlSession(
		dir, "session-user",
	); err != nil {
		t.Fatal(err)
	}

	if err := reserveCrawlSession(
		dir, "../invalid",
	); err == nil {
		t.Fatal("invalid session accepted")
	}

	t.Log("PASS: Concurrent reservation")
	t.Log("PASS: Duplicate session rejected")
	t.Log("PASS: Independent session accepted")
	t.Log("PASS: Invalid session rejected")
}
