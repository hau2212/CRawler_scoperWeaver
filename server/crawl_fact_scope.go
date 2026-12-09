package server

import (
	"context"
	"github.com/Autumn-27/artex/intercept"
)

// The task ID is supplied by agentsForTask, never by a model argument.
// Resolve again on every lookup so invalid/revoked bindings fail closed.
type crawlFactLookup struct {
	manager *Manager
	taskID  string
}

func (l crawlFactLookup) ResponseContaining(lines []string, from, to int64) (string, bool, error) {
	if l.manager == nil || l.manager.traffic == nil {
		return "", false, nil
	}
	ctx := intercept.WithTaskContext(context.Background(), l.taskID, "fact-provenance", nil)
	scope, err := l.manager.resolveAgentTrafficScope(ctx)
	if err != nil {
		return "", false, err
	}
	return l.manager.traffic.ResponseContainingForAgent(scope, lines, from, to)
}
