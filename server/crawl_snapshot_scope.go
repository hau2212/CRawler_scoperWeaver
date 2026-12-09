package server

import (
	"context"
	"strconv"
	"strings"

	"github.com/Autumn-27/artex/db"
	"github.com/Autumn-27/artex/traffic"
)

// Snapshot ownership is not yet stored independently of the live exchange.
// Until it is, missing live provenance must deny an agent read, not fall back
// to the finding's host or to client-provided identifiers.
func (s *Server) crawlSnapshotReadContext(ctx context.Context, findingID int64) (context.Context, error) {
	if s == nil || s.m == nil || s.m.pg == nil || s.m.traffic == nil || findingID <= 0 {
		return nil, errCrawlAgentScope
	}
	taskID, err := crawlTrafficTaskID(ctx)
	if err != nil {
		return nil, errCrawlAgentScope
	}
	f, err := s.m.pg.GetFinding(findingID)
	if err != nil || f == nil || !crawlSnapshotTaskMatches(taskID, f.TaskID) {
		return nil, errCrawlAgentScope
	}
	scope, err := s.m.resolveAgentTrafficScope(ctx)
	if err != nil {
		return nil, errCrawlAgentScope
	}
	return traffic.WithCrawlEvidenceScope(ctx, scope)
}

func crawlSnapshotTaskMatches(taskID string, owner *int64) bool {
	return owner != nil && *owner > 0 && taskID == strconv.FormatInt(*owner, 10)
}

func crawlSnapshotSourceIDs(findingID int64, bindings []db.FindingTrafficBinding) ([]string, error) {
	if findingID <= 0 {
		return nil, errCrawlAgentScope
	}
	ids := make([]string, 0, len(bindings))
	for _, b := range bindings {
		id := b.Snapshot.SourceTrafficID
		if b.FindingID != findingID || b.ID <= 0 || b.SnapshotID == "" || b.Snapshot.ID != b.SnapshotID || strings.TrimSpace(id) == "" || strings.TrimSpace(id) != id {
			return nil, errCrawlAgentScope
		}
		ids = append(ids, id)
	}
	return ids, nil
}

func (s *Server) checkCrawlSnapshotRead(ctx context.Context, findingID int64, bindings []db.FindingTrafficBinding) error {
	ids, err := crawlSnapshotSourceIDs(findingID, bindings)
	if err != nil {
		return errCrawlAgentScope
	}
	if err := s.m.traffic.CheckCrawlEvidence(ctx, ids); err != nil {
		return errCrawlAgentScope
	}
	return nil
}
