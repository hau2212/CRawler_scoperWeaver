package server

import (
	"context"
	"encoding/json"
	"github.com/Autumn-27/artex/agent"
	"github.com/Autumn-27/artex/intercept"
	"testing"
)

// Exercise the real tool entry point without a database: invalid context must
// be rejected before touching any server state, even when settings are absent.
func TestCrawlDirectBindContextV63(t *testing.T) {
	base := context.Background()
	mismatch := intercept.WithTaskContext(agent.WithRunInfo(base, agent.RunInfo{TaskID: 14}), "13", "worker", nil)
	for name, ctx := range map[string]context.Context{
		"missing":      base,
		"mismatch":     mismatch,
		"noncanonical": intercept.WithTaskContext(base, "013", "worker", nil),
	} {
		t.Run(name, func(t *testing.T) {
			s := &Server{}
			result, err := s.toolBindFindingTraffic().Call(ctx, json.RawMessage(`{"finding_id":"1","traffic_refs":[{"traffic_id":"foreign"}]}`), nil)
			if err != nil || !result.IsError {
				t.Fatalf("expected fail-closed result: %v %v", result, err)
			}
		})
	}
}
