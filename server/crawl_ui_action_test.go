package server

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/Autumn-27/artex/agent"
	"github.com/Autumn-27/artex/internal/apiinventory"
)

func TestCrawlUIActionRuntimeV643B(t *testing.T) {
	t.Setenv(crawlUIActionFlag, "1")
	t.Setenv("ARTEX_CRAWL_PROOF_ENABLED", "1")
	d := t.TempDir()
	for _, n := range []string{"crawl-bindings", "crawl-sessions", "crawl-reservations", "crawl-proof-keys", apiinventory.UIActionStoreDir} {
		if err := os.Mkdir(filepath.Join(d, n), 0700); err != nil {
			t.Fatal(err)
		}
	}
	m := &Manager{dir: d, tasks: map[string]*Task{"1": {ID: "1", Description: crawlTaskDescription("s1", "managed")}, "2": {ID: "2", Description: "standard"}}}
	s := CrawlSession{SessionID: "s1", ProjectID: "p1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8081, ProxyURL: "http://host.docker.internal:8081", TargetURL: "http://host.docker.internal:5101", PID: 123}
	data, err := json.Marshal(s)
	if err != nil {
		t.Fatal(err)
	}
	for n, b := range map[string][]byte{"crawl-sessions/s1.json": data, "crawl-reservations/s1.lock": nil, "crawl-proof-keys/s1.key": make([]byte, 32)} {
		if err := os.WriteFile(filepath.Join(d, n), b, 0600); err != nil {
			t.Fatal(err)
		}
	}
	if err := saveCrawlBinding(filepath.Join(d, "crawl-bindings"), s.ToBinding("1")); err != nil {
		t.Fatal(err)
	}
	run := agent.RunInfo{TaskID: 1, ExplorationID: 9, IntentID: 42}
	ctx := agent.WithRunInfo(context.Background(), run)
	browser := "s1-" + agent.WorkerSessionID(9, 42)
	raw := json.RawMessage(`{"trigger_name":"View Product","trigger_path":["Home","Products","View"],"action_type":"click"}`)
	a, err := m.recordCrawlUIAction(ctx, run, browser, raw)
	if err != nil || a.Scope.Owner.AccountTag != "alice" || a.Scope.Owner.RoleTag != "user" || a.Scope.IntentID != 42 || a.Status != "declared" {
		t.Fatal("valid managed declaration rejected", err)
	}
	if _, err := os.Stat(filepath.Join(d, apiinventory.UIActionStoreDir, "1", a.ActionID+".json")); err != nil {
		t.Fatal(err)
	}
	deny := func(c context.Context, r agent.RunInfo, b string, body json.RawMessage) {
		t.Helper()
		if _, err := m.recordCrawlUIAction(c, r, b, body); err == nil {
			t.Fatal("unexpected acceptance")
		}
	}
	deny(context.Background(), run, browser, raw)
	deny(ctx, run, "s1-exp9-worker-i43", raw)
	badRun := run
	badRun.IntentID = 43
	deny(ctx, badRun, browser, raw)
	standard := run
	standard.TaskID = 2
	deny(agent.WithRunInfo(context.Background(), standard), standard, browser, raw)
	deny(ctx, run, browser, json.RawMessage(`{"trigger_name":"x","trigger_path":["Home"],"action_type":"click","traffic_ids":["fake"]}`))
	t.Setenv(crawlUIActionFlag, "0")
	deny(ctx, run, browser, raw)
	t.Setenv(crawlUIActionFlag, "1")
	t.Setenv("ARTEX_CRAWL_PROOF_ENABLED", "0")
	deny(ctx, run, browser, raw)
	t.Setenv("ARTEX_CRAWL_PROOF_ENABLED", "1")
	if err := os.Remove(filepath.Join(d, "crawl-proof-keys", "s1.key")); err != nil {
		t.Fatal(err)
	}
	deny(ctx, run, browser, raw)
	entries, err := os.ReadDir(filepath.Join(d, apiinventory.UIActionStoreDir, "1"))
	if err != nil || len(entries) != 1 {
		t.Fatal("unexpected records", err)
	}
}
