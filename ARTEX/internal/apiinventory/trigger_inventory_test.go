package apiinventory

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestTriggerInventoryV646(t *testing.T) {
	root, s, o := observationFixtureV644B(t)
	if _, e := SaveUIBrowserObservation(root, s, obsJSONV644B(t, o)); e != nil {
		t.Fatal(e)
	}
	in := Input{TrafficID: "e1", Timestamp: *o.StartedAtMS / 1000, URL: s.Owner.TargetOrigin + o.Requests[0].Path + "?secret=private-value", Method: "GET", Status: 200, ContentType: "application/json", Owner: s.Owner}
	ob, e := BuildObservation(in)
	if e != nil {
		t.Fatal(e)
	}
	got, e := BuildTriggerInventory(root, s.Owner, []Input{in}, []ReviewedRoute{{Exact: ob.Key, Template: "/api/products/{id}"}})
	if e != nil || len(got.Actions) != 1 || len(got.Links) != 1 || got.Links[0].Status != "candidate" || got.Links[0].CandidateTrafficID != "e1" || got.Links[0].Endpoint == nil || got.Links[0].Endpoint.Path != "/api/products/{id}" || got.Actions[0].TriggerName != "View Product" || got.Inventory.UniqueTraffic != 1 {
		t.Fatal(got, e)
	}
	raw, _ := json.Marshal(got)
	if strings.Contains(string(raw), "private-value") {
		t.Fatal("query value leaked")
	}
	a, e := NewUIActionDeclaration(s, []byte(`{"trigger_name":"Other","trigger_path":["Home"],"action_type":"click"}`))
	if e != nil {
		t.Fatal(e)
	}
	if e = SaveUIActionDeclaration(root, a); e != nil {
		t.Fatal(e)
	}
	got, e = BuildTriggerInventory(root, s.Owner, []Input{in}, nil)
	if e != nil || got.MissingObservations != 1 || len(got.Links) != 1 || got.Links[0].Status != "unknown" || got.Links[0].CandidateTrafficID != "" || got.Links[0].Endpoint != nil {
		t.Fatal(got, e)
	}
	other := in
	other.Owner.AccountTag = "bob"
	if _, e = BuildTriggerInventory(root, s.Owner, []Input{other}, nil); e == nil {
		t.Fatal("wrong owner accepted")
	}
}
func TestTriggerInventoryRejectV646(t *testing.T) {
	root, s, o := observationFixtureV644B(t)
	wrong := s.Owner
	wrong.RoleTag = "admin"
	if _, _, e := LoadTriggerActions(root, wrong); e == nil {
		t.Fatal("wrong owner accepted")
	}
	p := filepath.Join(root, s.Owner.TaskID, o.ActionID+".json")
	if e := os.Chmod(p, 0644); e != nil {
		t.Fatal(e)
	}
	if _, _, e := LoadTriggerActions(root, s.Owner); e == nil {
		t.Fatal("unsafe file accepted")
	}
	if e := os.Remove(p); e != nil {
		t.Fatal(e)
	}
	if e := os.Symlink("/dev/null", p); e != nil {
		t.Fatal(e)
	}
	if _, _, e := LoadTriggerActions(root, s.Owner); e == nil {
		t.Fatal("symlink accepted")
	}
}
func TestTriggerInventoryOrphanV646(t *testing.T) {
	root, s, o := observationFixtureV644B(t)
	if _, e := SaveUIBrowserObservation(root, s, obsJSONV644B(t, o)); e != nil {
		t.Fatal(e)
	}
	if e := os.Remove(filepath.Join(root, s.Owner.TaskID, o.ActionID+".json")); e != nil {
		t.Fatal(e)
	}
	if _, _, e := LoadTriggerActions(root, s.Owner); e == nil {
		t.Fatal("orphan accepted")
	}
}
