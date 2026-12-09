package server

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/Autumn-27/artex/agent"
	"github.com/Autumn-27/artex/intercept"
	"github.com/Autumn-27/artex/traffic"
)

var errCrawlAgentScope = errors.New("traffic task context unavailable")

// Resolve on each invocation, not on a global active-task selection. Both
// runtime contexts are server-created; disagreement is a hard denial.
func crawlTrafficTaskID(ctx context.Context) (string, error) {
	taskID := intercept.TrafficTaskIDFromContext(ctx)
	runID := agent.RunInfoFrom(ctx).TaskID
	if runID < 0 {
		return "", errCrawlAgentScope
	}
	if runID > 0 {
		id := strconv.FormatInt(runID, 10)
		if taskID != "" && taskID != id {
			return "", errCrawlAgentScope
		}
		taskID = id
	}
	id, err := strconv.ParseInt(taskID, 10, 64)
	if err != nil || id <= 0 || strconv.FormatInt(id, 10) != taskID {
		return "", errCrawlAgentScope
	}
	return taskID, nil
}

// A nil identity with nil error means STANDARD, not unrestricted access.
// A managed marker with missing/invalid binding must never downgrade to standard.
func (m *Manager) resolveAgentTrafficScope(ctx context.Context) (*traffic.CrawlProofIdentity, error) {
	id, err := crawlTrafficTaskID(ctx)
	if err != nil {
		return nil, errCrawlAgentScope
	}
	task, ok := m.Task(id)
	if !ok || task == nil || task.ID != id {
		return nil, errCrawlAgentScope
	}
	sessionID, managed, err := managedCrawlSessionID(task.Description)
	if err != nil {
		return nil, errCrawlAgentScope
	}
	path := filepath.Join(m.dir, "crawl-bindings", id+".json")
	if !managed {
		// A binding without its marker is inconsistent, not a standard task.
		if _, err := os.Lstat(path); !os.IsNotExist(err) {
			return nil, errCrawlAgentScope
		}
		return nil, nil
	}
	if !crawlPrivateDir(filepath.Dir(path)) || !crawlPrivateFile(path, 16384) {
		return nil, errCrawlAgentScope
	}
	binding, err := resolveCrawlBinding(m.dir, id)
	if err != nil || binding.SessionID != sessionID {
		return nil, errCrawlAgentScope
	}
	origin := strings.TrimSuffix(binding.TargetURL, "/")
	identity, key, err := crawlNativeProofResolver(m.dir)(sessionID, origin)
	clear(key)
	if err != nil || identity.TaskID != id {
		return nil, errCrawlAgentScope
	}
	return &identity, nil
}
