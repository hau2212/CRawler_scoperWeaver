package server

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/Autumn-27/artex/agent"
	"github.com/Autumn-27/artex/intercept"
)

func TestCrawlAgentScopeV63(t *testing.T) {
	d := t.TempDir()
	for _, name := range []string{"crawl-bindings", "crawl-sessions", "crawl-reservations", "crawl-proof-keys"} {
		if err := os.Mkdir(filepath.Join(d, name), 0700); err != nil {
			t.Fatal(err)
		}
	}
	m := &Manager{dir: d, tasks: map[string]*Task{"1": {ID: "1", Description: crawlTaskDescription("s1", "managed")}, "2": {ID: "2", Description: "standard"}}}
	ctx := func(id string) context.Context {
		return intercept.WithTaskContext(context.Background(), id, "worker", nil)
	}
	deny := func(c context.Context) {
		t.Helper()
		if _, err := m.resolveAgentTrafficScope(c); err == nil {
			t.Fatal("unexpected permission")
		}
	}
	deny(context.Background())
	deny(ctx("99"))
	deny(ctx("1"))
	deny(agent.WithRunInfo(ctx("1"), agent.RunInfo{TaskID: 2}))
	if scope, err := m.resolveAgentTrafficScope(ctx("2")); scope != nil || err != nil {
		t.Fatal("standard rejected", err)
	}
	s := CrawlSession{SessionID: "s1", ProjectID: "p1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8081, ProxyURL: "http://host.docker.internal:8081", TargetURL: "http://host.docker.internal:5101", PID: 123}
	write := func(name string, data []byte) {
		t.Helper()
		if err := os.WriteFile(filepath.Join(d, name), data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	data, err := json.Marshal(s)
	if err != nil {
		t.Fatal(err)
	}
	write("crawl-sessions/s1.json", data)
	write("crawl-reservations/s1.lock", nil)
	write("crawl-proof-keys/s1.key", make([]byte, 32))
	if err := saveCrawlBinding(filepath.Join(d, "crawl-bindings"), s.ToBinding("1")); err != nil {
		t.Fatal(err)
	}
	for _, c := range []context.Context{ctx("1"), agent.WithRunInfo(context.Background(), agent.RunInfo{TaskID: 1}), agent.WithRunInfo(ctx("1"), agent.RunInfo{TaskID: 1})} {
		scope, err := m.resolveAgentTrafficScope(c)
		if err != nil || scope == nil || scope.TaskID != "1" || scope.SessionID != "s1" || scope.AccountTag != "alice" {
			t.Fatal("managed rejected", err)
		}
	}
	m.tasks["1"].Description = "marker removed"
	deny(ctx("1"))
	m.tasks["1"].Description = crawlTaskDescription("s1", "managed")
	if err := os.Remove(filepath.Join(d, "crawl-proof-keys/s1.key")); err != nil {
		t.Fatal(err)
	}
	deny(ctx("1"))
	t.Log("PASS: context mismatch, unknown task, valid managed and standard, missing key, marker removal")
}
