package server

import (
	"context"
	"encoding/json"
	"errors"
	"github.com/Autumn-27/artex/agent"
	"github.com/Autumn-27/artex/internal/apiinventory"
	"os"
	"path/filepath"
	"strconv"
)

func (m *Manager) recordCrawlUIObservation(ctx context.Context, expected agent.RunInfo, browser string, raw json.RawMessage) (apiinventory.UIObservationRecord, error) {
	var zero apiinventory.UIObservationRecord
	bad := errors.New("managed UI observation unavailable")
	if os.Getenv(crawlUIActionFlag) != "1" || os.Getenv("ARTEX_CRAWL_PROOF_ENABLED") != "1" || ctx.Err() != nil {
		return zero, bad
	}
	run := agent.RunInfoFrom(ctx)
	if expected.TaskID <= 0 || expected.ExplorationID <= 0 || expected.IntentID <= 0 || run.TaskID != expected.TaskID || run.ExplorationID != expected.ExplorationID || run.IntentID != expected.IntentID {
		return zero, bad
	}
	id, e := m.resolveAgentTrafficScope(ctx)
	if e != nil || id == nil || id.TaskID != strconv.FormatInt(run.TaskID, 10) {
		return zero, bad
	}
	exact := id.SessionID + "-" + agent.WorkerSessionID(run.ExplorationID, run.IntentID)
	if browser != exact {
		return zero, bad
	}
	owner := apiinventory.Ownership{ProjectID: id.ProjectID, TaskID: id.TaskID, SessionID: id.SessionID, AccountTag: id.AccountTag, RoleTag: id.RoleTag, ProxyPort: id.ProxyPort, TargetOrigin: id.TargetOrigin}
	return apiinventory.SaveUIBrowserObservation(filepath.Join(m.dir, apiinventory.UIActionStoreDir), apiinventory.UIActionScope{Owner: owner, IntentID: run.IntentID, BrowserSession: exact}, raw)
}
