package server

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strconv"

	"github.com/Autumn-27/artex/agent"
	"github.com/Autumn-27/artex/internal/apiinventory"
)

const crawlUIActionFlag = "ARTEX_CRAWL_UI_ACTIONS_ENABLED"

// Re-resolve identity at call time, even for resumed workers. The worker's
// expected run and browser namespace must match the server-created context.
func (m *Manager) recordCrawlUIAction(ctx context.Context, expected agent.RunInfo, browser string, raw json.RawMessage) (apiinventory.UIActionDeclaration, error) {
	bad := errors.New("managed UI action unavailable")
	var zero apiinventory.UIActionDeclaration
	if os.Getenv(crawlUIActionFlag) != "1" || os.Getenv("ARTEX_CRAWL_PROOF_ENABLED") != "1" || ctx.Err() != nil {
		return zero, bad
	}
	run := agent.RunInfoFrom(ctx)
	if expected.TaskID <= 0 || expected.ExplorationID <= 0 || expected.IntentID <= 0 || run.TaskID != expected.TaskID || run.ExplorationID != expected.ExplorationID || run.IntentID != expected.IntentID {
		return zero, bad
	}
	id, err := m.resolveAgentTrafficScope(ctx)
	if err != nil || id == nil || id.TaskID != strconv.FormatInt(run.TaskID, 10) {
		return zero, bad
	}
	exactBrowser := id.SessionID + "-" + agent.WorkerSessionID(run.ExplorationID, run.IntentID)
	if browser != exactBrowser {
		return zero, bad
	}
	owner := apiinventory.Ownership{ProjectID: id.ProjectID, TaskID: id.TaskID, SessionID: id.SessionID, AccountTag: id.AccountTag, RoleTag: id.RoleTag, ProxyPort: id.ProxyPort, TargetOrigin: id.TargetOrigin}
	a, err := apiinventory.NewUIActionDeclaration(apiinventory.UIActionScope{Owner: owner, IntentID: run.IntentID, BrowserSession: exactBrowser}, raw)
	if err != nil {
		return zero, bad
	}
	if err := apiinventory.SaveUIActionDeclaration(filepath.Join(m.dir, apiinventory.UIActionStoreDir), a); err != nil {
		return zero, bad
	}
	return a, nil
}
