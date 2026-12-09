package server

import (
	"github.com/Autumn-27/artex/db"
	"testing"
)

func TestCrawlSnapshotIdentityV63(t *testing.T) {
	owner := int64(13)
	zero := int64(0)
	if !crawlSnapshotTaskMatches("13", &owner) || crawlSnapshotTaskMatches("14", &owner) || crawlSnapshotTaskMatches("013", &owner) || crawlSnapshotTaskMatches("13", nil) || crawlSnapshotTaskMatches("0", &zero) {
		t.Fatal("invalid task ownership decision")
	}
	a := db.FindingTrafficBinding{ID: 1, FindingID: 10, SnapshotID: "s1", Snapshot: db.TrafficEvidenceSnapshot{ID: "s1", SourceTrafficID: "traffic-a"}}
	b := a
	b.ID = 2
	b.SnapshotID = "s2"
	b.Snapshot.ID = "s2"
	b.Snapshot.SourceTrafficID = "traffic-b"
	if ids, err := crawlSnapshotSourceIDs(10, []db.FindingTrafficBinding{a, b}); err != nil || len(ids) != 2 || ids[0] != "traffic-a" || ids[1] != "traffic-b" {
		t.Fatal("valid source IDs rejected", ids, err)
	}
	if ids, err := crawlSnapshotSourceIDs(10, nil); err != nil || len(ids) != 0 {
		t.Fatal("empty evidence rejected", err)
	}
	for name, mutate := range map[string]func(*db.FindingTrafficBinding){
		"foreign finding":     func(b *db.FindingTrafficBinding) { b.FindingID = 11 },
		"invalid binding":     func(b *db.FindingTrafficBinding) { b.ID = 0 },
		"missing snapshot":    func(b *db.FindingTrafficBinding) { b.SnapshotID = "" },
		"mismatched snapshot": func(b *db.FindingTrafficBinding) { b.Snapshot.ID = "other" },
		"missing source":      func(b *db.FindingTrafficBinding) { b.Snapshot.SourceTrafficID = "" },
		"invalid source":      func(b *db.FindingTrafficBinding) { b.Snapshot.SourceTrafficID = " traffic-b " },
	} {
		t.Run(name, func(t *testing.T) {
			bad := b
			mutate(&bad)
			if ids, err := crawlSnapshotSourceIDs(10, []db.FindingTrafficBinding{a, bad}); err == nil || ids != nil {
				t.Fatal("invalid batch accepted", ids, err)
			}
		})
	}
	t.Log("PASS: exact finding task ownership and whole-batch snapshot reference validation")
}
