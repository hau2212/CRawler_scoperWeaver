package server

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/Autumn-27/artex/agent"
	"github.com/Autumn-27/artex/internal/apiinventory"
)

func TestCrawlUIObservationRuntimeV644B(t *testing.T) {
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

	now := time.Now().UnixMilli()
	p := "/products"
	status := 200
	obs := apiinventory.UIBrowserObservation{Version: 1, Source: "agent_browser_observation", CorrelationStatus: "unverified", ActionID: a.ActionID, BrowserSession: browser, TargetOrigin: s.TargetURL, ActionType: "click", ActionStatus: "completed", BeforePath: &p, AfterPath: &p, StartedAtMS: &now, ActionEndedAtMS: &now, EndedAtMS: &now, Requests: []apiinventory.UIObservedRequest{{Sequence: 1, Method: "GET", Path: "/api/products/101", ResourceType: "xhr", ObservedAtMS: now, Phase: "action", Status: &status}}}
	body, e := json.Marshal(obs)
	if e != nil {
		t.Fatal(e)
	}
	if _, e = m.recordCrawlUIObservation(ctx, run, browser+"-wrong", body); e == nil {
		t.Fatal("wrong browser accepted")
	}
	if _, e = m.recordCrawlUIObservation(context.Background(), run, browser, body); e == nil {
		t.Fatal("missing context accepted")
	}
	rec, e := m.recordCrawlUIObservation(ctx, run, browser, body)
	if e != nil || rec.Scope != a.Scope || rec.Observation.CorrelationStatus != "unverified" {
		t.Fatal("valid observation rejected", e)
	}
	if _, e = m.recordCrawlUIObservation(ctx, run, browser, body); e == nil {
		t.Fatal("duplicate accepted")
	}
	t.Setenv(crawlUIActionFlag, "0")
	if _, e = m.recordCrawlUIObservation(ctx, run, browser, body); e == nil {
		t.Fatal("disabled flag accepted")
	}
}
