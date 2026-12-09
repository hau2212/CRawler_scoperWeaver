package agent

import (
	"context"
	"encoding/json"
	"github.com/Autumn-27/artex/internal/apiinventory"
	"github.com/Autumn-27/norma/permission"
	actool "github.com/Autumn-27/norma/tool"
)

type CrawlUIObservationRecorder func(context.Context, RunInfo, string, json.RawMessage) (apiinventory.UIObservationRecord, error)

func (w *Worker) SetCrawlUIObservationRecorder(r CrawlUIObservationRecorder) {
	w.crawlUIObservationRecorder = r
}
func (w *Worker) crawlUIObservationTool(run RunInfo, workerSession string) actool.CoreTool {
	if w.crawlRuntime == nil || w.crawlUIActionRecorder == nil || w.crawlUIObservationRecorder == nil || run.TaskID <= 0 || run.ExplorationID <= 0 || run.IntentID <= 0 {
		return nil
	}
	browser := w.crawlRuntime.SessionID + "-" + workerSession
	record := w.crawlUIObservationRecorder
	return actool.Build(actool.Spec{
		Name:        apiinventory.UIObservationToolName,
		Description: "Store the exact JSON object returned by the managed Playwright action observation helper, serialized as observation_json. Submit only output from the action actually executed by your assigned browser. Do not invent observations or include raw headers, query values, bodies or secrets. This records an unverified report, not a confirmed API mapping.",
		Schema:      map[string]any{"type": "object", "additionalProperties": false, "required": []string{"observation_json"}, "properties": map[string]any{"observation_json": map[string]any{"type": "string", "maxLength": 524288}}},
		Permissions: func(context.Context, json.RawMessage, permission.Context) permission.Decision {
			return permission.Allowed()
		},
		ReadOnly: func(json.RawMessage) bool { return false },
		Run: func(ctx context.Context, raw json.RawMessage, _ *actool.ToolContext) (actool.Result, error) {
			b, e := apiinventory.DecodeUIObservationToolInput(raw)
			if e != nil {
				return actool.Errorf("invalid UI observation input"), nil
			}
			r, e := record(ctx, run, browser, b)
			if e != nil {
				return actool.Errorf("UI observation rejected or unavailable; correlation remains unknown"), nil
			}
			result, _ := json.Marshal(map[string]string{"action_id": r.Observation.ActionID, "status": "unverified"})
			return actool.Text(string(result)), nil
		},
	})
}
func crawlUIObservationGuidance(tools []actool.CoreTool) string {
	for _, t := range tools {
		if t.Name() == apiinventory.UIObservationToolName {
			return "\n\nAfter the optional Playwright observation helper returns, call record_ui_observation with observation_json containing the exact returned observation object serialized as JSON. Never reconstruct missing fields, guess requests, or repeat the action to obtain evidence. If output is incomplete or unavailable, leave the mapping unknown. The result is an unverified report; only the later correlation engine can compare it with captured HTTP traffic."
		}
	}
	return ""
}
