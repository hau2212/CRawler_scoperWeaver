package server

import (
	"context"
	"strconv"
	"strings"

	"github.com/Autumn-27/artex/db"
	"github.com/Autumn-27/artex/intercept"
	"github.com/Autumn-27/artex/traffic"
)

// No user-selected task identity is trusted. The record adapter is attached to
// the server's task bundle; manual bind derives its task from the finding row.
func (s *Server) prepareCrawlEvidence(ctx context.Context, taskID string, refs []db.TrafficRef) (context.Context, error) {
	if len(refs) == 0 {
		return ctx, nil
	}
	if s == nil || s.m == nil || s.m.traffic == nil {
		return nil, errCrawlAgentScope
	}
	if previous := intercept.TrafficTaskIDFromContext(ctx); previous != "" && previous != taskID {
		return nil, errCrawlAgentScope
	}
	ctx = intercept.WithTaskContext(ctx, taskID, "evidence", nil)
	scope, err := s.m.resolveAgentTrafficScope(ctx)
	if err != nil {
		return nil, err
	}
	ctx, err = traffic.WithCrawlEvidenceScope(ctx, scope)
	if err != nil {
		return nil, err
	}
	ids := make([]string, 0, len(refs))
	for _, ref := range refs {
		ids = append(ids, strings.TrimSpace(ref.TrafficID))
	}
	if err := s.m.traffic.CheckCrawlEvidence(ctx, ids); err != nil {
		return nil, err
	}
	return ctx, nil
}

type crawlFindingRecorder struct {
	server *Server
	taskID string
}

func (r crawlFindingRecorder) Record(ctx context.Context, input db.RecordFindingInput, refs []db.TrafficRef) (*db.RecordedFinding, error) {
	if r.server == nil || input.TaskID <= 0 || strconv.FormatInt(input.TaskID, 10) != r.taskID {
		return nil, errCrawlAgentScope
	}
	ctx, err := r.server.prepareCrawlEvidence(ctx, r.taskID, refs)
	if err != nil {
		return nil, err
	}
	return r.server.evidenceStore().Record(ctx, input, refs)
}
