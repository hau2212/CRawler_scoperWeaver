package agent

import (
	"context"
	"encoding/json"
	"github.com/Autumn-27/artex/internal/apiinventory"
	"testing"
)

func TestCrawlUIObservationVisibilityV644B(t *testing.T) {
	w := &Worker{}
	run := RunInfo{TaskID: 1, ExplorationID: 9, IntentID: 42}
	session := WorkerSessionID(9, 42)
	w.SetCrawlUIObservationRecorder(func(context.Context, RunInfo, string, json.RawMessage) (apiinventory.UIObservationRecord, error) {
		return apiinventory.UIObservationRecord{}, nil
	})
	if w.crawlUIObservationTool(run, session) != nil {
		t.Fatal("standard tool exposed")
	}
	w.SetCrawlRuntime("http://host.docker.internal:8081", "s1")
	if w.crawlUIObservationTool(run, session) != nil {
		t.Fatal("declaration disabled")
	}
	w.SetCrawlUIActionRecorder(func(context.Context, RunInfo, string, json.RawMessage) (apiinventory.UIActionDeclaration, error) {
		return apiinventory.UIActionDeclaration{}, nil
	})
	if tool := w.crawlUIObservationTool(run, session); tool == nil || tool.Name() != apiinventory.UIObservationToolName {
		t.Fatal("managed tool missing")
	}
	if w.crawlUIObservationTool(RunInfo{}, session) != nil {
		t.Fatal("invalid run accepted")
	}
}
