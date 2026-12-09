package agent

import (
	"context"
	"encoding/json"
	"testing"

	"github.com/Autumn-27/artex/internal/apiinventory"
)

func TestCrawlUIActionToolVisibilityV643B(t *testing.T) {
	w := &Worker{}
	run := RunInfo{TaskID: 1, ExplorationID: 9, IntentID: 42}
	workerSession := WorkerSessionID(9, 42)
	if w.crawlUIActionTool(run, workerSession) != nil {
		t.Fatal("standard worker exposed action tool")
	}
	w.SetCrawlUIActionRecorder(func(context.Context, RunInfo, string, json.RawMessage) (apiinventory.UIActionDeclaration, error) {
		return apiinventory.UIActionDeclaration{}, nil
	})
	if w.crawlUIActionTool(run, workerSession) != nil {
		t.Fatal("unmanaged worker exposed action tool")
	}
	w.SetCrawlRuntime("http://host.docker.internal:8081", "s1")
	tool := w.crawlUIActionTool(run, workerSession)
	if tool == nil || tool.Name() != apiinventory.UIActionToolName {
		t.Fatal("managed tool missing")
	}
	if w.crawlUIActionTool(RunInfo{}, workerSession) != nil {
		t.Fatal("invalid run exposed action tool")
	}
	w.SetCrawlUIActionRecorder(nil)
	if w.crawlUIActionTool(run, workerSession) != nil {
		t.Fatal("disabled tool exposed")
	}
}
