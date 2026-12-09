package apiinventory

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func observationFixtureV644B(t *testing.T) (string, UIActionScope, UIBrowserObservation) {
	t.Helper()
	root := t.TempDir()
	if e := os.Chmod(root, 0700); e != nil {
		t.Fatal(e)
	}
	scope := UIActionScope{Owner: Ownership{ProjectID: "p1", TaskID: "1", SessionID: "s1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8081, TargetOrigin: "http://host.docker.internal:5101"}, IntentID: 42, BrowserSession: "s1-exp9-worker-i42"}
	a, e := NewUIActionDeclaration(scope, []byte(`{"trigger_name":"View Product","trigger_path":["Home","Products"],"action_type":"click"}`))
	if e != nil {
		t.Fatal(e)
	}
	if e = SaveUIActionDeclaration(root, a); e != nil {
		t.Fatal(e)
	}
	ts := time.Now().UnixMilli()
	p := "/products"
	status := 200
	o := UIBrowserObservation{Version: 1, Source: "agent_browser_observation", CorrelationStatus: "unverified", ActionID: a.ActionID, BrowserSession: scope.BrowserSession, TargetOrigin: scope.Owner.TargetOrigin, ActionType: "click", ActionStatus: "completed", BeforePath: &p, AfterPath: &p, StartedAtMS: &ts, ActionEndedAtMS: &ts, EndedAtMS: &ts, Requests: []UIObservedRequest{{Sequence: 1, Method: "GET", Path: "/api/products/101", ResourceType: "xhr", ObservedAtMS: ts, Phase: "action", Status: &status}}}
	return root, scope, o
}
func obsJSONV644B(t *testing.T, o UIBrowserObservation) []byte {
	t.Helper()
	b, e := json.Marshal(o)
	if e != nil {
		t.Fatal(e)
	}
	return b
}
func TestUIObservationStoreV644B(t *testing.T) {
	root, s, o := observationFixtureV644B(t)
	raw := obsJSONV644B(t, o)
	rec, e := SaveUIBrowserObservation(root, s, raw)
	if e != nil || rec.Scope != s || rec.Observation.CorrelationStatus != "unverified" {
		t.Fatal(e)
	}
	p := filepath.Join(root, "1", "observations", o.ActionID+".json")
	st, e := os.Stat(p)
	if e != nil || st.Mode().Perm() != 0600 {
		t.Fatal("bad permissions", e)
	}
	if _, e = SaveUIBrowserObservation(root, s, raw); e == nil {
		t.Fatal("duplicate accepted")
	}
}
func TestUIObservationRejectV644B(t *testing.T) {
	root, s, o := observationFixtureV644B(t)
	raw := obsJSONV644B(t, o)
	cases := []string{strings.Replace(string(raw), `"version":1`, `"version":1,"version":1`, 1), strings.Replace(string(raw), `"sequence":1`, `"sequence":1,"sequence":1`, 1), strings.Replace(string(raw), `"sequence":1`, `"sequence":1,"traffic_id":"fake"`, 1), strings.Replace(string(raw), `"unverified"`, `"verified"`, 1), strings.Replace(string(raw), `/api/products/101`, `/api/products/101?token=x`, 1), strings.Replace(string(raw), `"failed":false`, `"failed":null`, 1), strings.Replace(string(raw), `"failed":false`, `"failed":false,"verified":true`, 1)}
	for i, b := range cases {
		if _, e := SaveUIBrowserObservation(root, s, []byte(b)); e == nil {
			t.Fatalf("accepted malformed case %d", i)
		}
	}
	wrong := s
	wrong.Owner.AccountTag = "bob"
	if _, e := SaveUIBrowserObservation(root, wrong, raw); e == nil {
		t.Fatal("cross-account accepted")
	}
	wrong = s
	wrong.IntentID++
	if _, e := SaveUIBrowserObservation(root, wrong, raw); e == nil {
		t.Fatal("cross-intent accepted")
	}
	wrong = s
	wrong.BrowserSession += "-other"
	if _, e := SaveUIBrowserObservation(root, wrong, raw); e == nil {
		t.Fatal("cross-browser accepted")
	}
	o.ActionID = strings.Repeat("0", 32)
	if _, e := SaveUIBrowserObservation(root, s, obsJSONV644B(t, o)); e == nil {
		t.Fatal("unknown action accepted")
	}
}
func TestUIObservationEnvelopeV644B(t *testing.T) {
	_, _, o := observationFixtureV644B(t)
	raw := obsJSONV644B(t, o)
	b, _ := json.Marshal(map[string]string{"observation_json": string(raw)})
	if _, e := DecodeUIObservationToolInput(b); e != nil {
		t.Fatal(e)
	}
	if _, e := DecodeUIObservationToolInput([]byte(`{"observation_json":"x","owner":"fake"}`)); e == nil {
		t.Fatal("accepted envelope field")
	}
}
func TestUIObservationSymlinkV644B(t *testing.T) {
	root, s, o := observationFixtureV644B(t)
	if e := os.Symlink(t.TempDir(), filepath.Join(root, "1", "observations")); e != nil {
		t.Fatal(e)
	}
	if _, e := SaveUIBrowserObservation(root, s, obsJSONV644B(t, o)); e == nil {
		t.Fatal("symlink accepted")
	}
}
