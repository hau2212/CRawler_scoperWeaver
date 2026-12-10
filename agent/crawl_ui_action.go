package agent

import (
	"context"
	"encoding/json"

	"github.com/Autumn-27/artex/internal/apiinventory"
	"github.com/Autumn-27/norma/permission"
	actool "github.com/Autumn-27/norma/tool"
)

// The recorder is installed only by the trusted managed-crawl runtime.
// Its run and browser arguments come from the worker, not the tool payload.
type CrawlUIActionRecorder func(context.Context, RunInfo, string, json.RawMessage) (apiinventory.UIActionDeclaration, error)

func (w *Worker) SetCrawlUIActionRecorder(r CrawlUIActionRecorder) { w.crawlUIActionRecorder = r }

func (w *Worker) crawlUIActionTool(run RunInfo, workerSession string) actool.CoreTool {
	if w.crawlRuntime == nil || w.crawlUIActionRecorder == nil || run.TaskID <= 0 || run.ExplorationID <= 0 || run.IntentID <= 0 {
		return nil
	}
	browser := w.crawlRuntime.SessionID + "-" + workerSession
	record := w.crawlUIActionRecorder
	return actool.Build(actool.Spec{
		Name:        apiinventory.UIActionToolName,
		Description: apiinventory.UIActionToolDescription,
		Schema:      apiinventory.UIActionInputSchema(),
		Permissions: func(context.Context, json.RawMessage, permission.Context) permission.Decision {
			return permission.Allowed()
		},
		ReadOnly: func(json.RawMessage) bool { return false },
		Run: func(ctx context.Context, raw json.RawMessage, _ *actool.ToolContext) (actool.Result, error) {
			if _, err := apiinventory.DecodeUIActionDraft(raw); err != nil {
				return actool.Errorf("invalid UI action declaration"), nil
			}
			a, err := record(ctx, run, browser, raw)
			if err != nil {
				return actool.Errorf("UI action declaration unavailable; do not claim a verified trigger"), nil
			}
			result, _ := json.Marshal(map[string]string{"action_id": a.ActionID, "status": a.Status})
			return actool.Text(string(result)), nil
		},
	})
}

func crawlUIActionGuidance(tools []actool.CoreTool) string {
	for _, t := range tools {
		if t.Name() == apiinventory.UIActionToolName {
			return "\n\n**Managed API crawling UI labels**: before each intended safe browser action, call record_ui_action with a short business name, observed UI path and action type. Use the assigned browser only. Do not include credentials, typed input values, tokens, personal data or guessed UI paths. A declaration is not execution evidence or a verified API mapping. For approved safe click or navigation actions, prefer the optional managed UI action observation helper at /app/skills/playwright-cli/references/artex-ui-action-tracker.md. Use the returned action ID and exact assigned browser session; do not repeat an already executed action. The helper output is unverified; if unavailable, continue the authorized workflow and report unknown correlation. Continue using the authorized UI and existing scope limits; never exploit or bypass authorization, and create, change or delete data only where the managed proxy's write policy is lab_full. If the tool fails, report that the trigger is unknown rather than inventing evidence."
		}
	}
	return ""
}
