package apiinventory

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestProjectInventoryV647(t *testing.T) {
	root, s, o := observationFixtureV644B(t)
	if _, e := SaveUIBrowserObservation(root, s, obsJSONV644B(t, o)); e != nil {
		t.Fatal(e)
	}
	in := Input{TrafficID: "e1", Timestamp: *o.StartedAtMS / 1000, URL: s.Owner.TargetOrigin + o.Requests[0].Path + "?secret=private-value", Method: "GET", Status: 200, ContentType: "application/json", Owner: s.Owner}
	a, e := BuildTriggerInventory(root, s.Owner, []Input{in}, nil)
	if e != nil {
		t.Fatal(e)
	}
	in.Owner.TaskID = "999"
	in.Owner.AccountTag = "second"
	in.Owner.RoleTag = "admin"
	in.TrafficID = "e2"
	b, e := BuildTriggerInventory(root, in.Owner, []Input{in}, nil)
	if e != nil {
		t.Fatal(e)
	}
	got, e := MergeProjectInventory([]TriggerSnapshot{a, b}, InventoryFilter{})
	if e != nil || got.Stats.UniqueAPIs != 1 || got.Stats.Requests != 2 || got.Stats.CandidateLinks != 1 || len(got.Endpoints[0].Accounts) != 2 {
		t.Fatal(got, e)
	}
	if len(got.Endpoints[0].TriggerPreview) != 1 || got.Endpoints[0].TriggerPreview[0].Status != "candidate" {
		t.Fatal("missing candidate preview")
	}
	raw, _ := json.Marshal(got)
	if strings.Contains(string(raw), "private-value") {
		t.Fatal("query value leaked")
	}
	filtered, e := MergeProjectInventory([]TriggerSnapshot{a, b}, InventoryFilter{Account: "second"})
	if e != nil || filtered.Stats.Requests != 1 || filtered.Stats.CandidateLinks != 0 {
		t.Fatal(filtered, e)
	}
	if _, e = MergeProjectInventory([]TriggerSnapshot{a, a}, InventoryFilter{}); e == nil {
		t.Fatal("duplicate task accepted")
	}
	filtered, e = MergeProjectInventory([]TriggerSnapshot{a, b}, InventoryFilter{Trigger: "no such action"})
	if e != nil || filtered.Stats.UniqueAPIs != 0 {
		t.Fatal(filtered, e)
	}
	b.Owner.ProjectID = "other"
	if _, e = MergeProjectInventory([]TriggerSnapshot{a, b}, InventoryFilter{}); e == nil {
		t.Fatal("cross project accepted")
	}
}
