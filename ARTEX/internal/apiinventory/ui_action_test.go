package apiinventory

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

const actionFixtureV643 = `{"trigger_name":"View Product Detail","trigger_path":["Home","Products","View Detail"],"action_type":"click","element_text":"View Detail"}`

func actionScopeV643() UIActionScope {
	return UIActionScope{Owner: fixture().Owner, IntentID: 42, BrowserSession: "session-admin-worker-i42"}
}

func TestUIActionDeclarationV643(t *testing.T) {
	s := actionScopeV643()
	before := time.Now().UnixMilli()
	a, e := NewUIActionDeclaration(s, []byte(actionFixtureV643))
	if e != nil {
		t.Fatal(e)
	}
	b, e := NewUIActionDeclaration(s, []byte(actionFixtureV643))
	if e != nil {
		t.Fatal(e)
	}
	if a.ActionID == b.ActionID || len(a.ActionID) != 32 || a.Scope != s || a.Status != "declared" || a.DeclaredAtMS < before || a.DeclaredAtMS > time.Now().UnixMilli() || len(a.TriggerPath) != 3 || a.TriggerName != "View Product Detail" {
		t.Fatal(a, b)
	}
	raw, _ := json.Marshal(a)
	if strings.Contains(string(raw), `"traffic_ids"`) || strings.Contains(string(raw), `"matched"`) {
		t.Fatal("invented evidence")
	}
}
func TestUIActionRejectClaimsV643(t *testing.T) {
	for _, k := range []string{"owner", "account", "project_id", "task_id", "intent_id", "session_id", "browser_session", "status", "traffic_ids", "action_id", "declared_at_ms", "trigger_name", "Trigger_Name"} {
		raw := strings.TrimSuffix(actionFixtureV643, "}") + `,"` + k + `":"fake"}`
		if _, e := DecodeUIActionDraft([]byte(raw)); e == nil {
			t.Fatal("accepted extra or duplicate key", k)
		}
	}
	for _, raw := range []string{"null", `[]`, actionFixtureV643 + ` {}`, `{"trigger_name":"x","trigger_path":[],"action_type":"click"}`, `{"trigger_name":"x","trigger_path":["Home"],"action_type":"execute_shell"}`, `{"trigger_name":"x","trigger_path":[null],"action_type":"click"}`, `{"trigger_name":"x\u0000","trigger_path":["Home"],"action_type":"click"}`, `{"trigger_name":"x","trigger_path":["Home"],"action_type":"click","element_text":null}`, strings.Repeat("x", 17000)} {
		if _, e := DecodeUIActionDraft([]byte(raw)); e == nil {
			t.Fatal("accepted malformed action")
		}
	}
}
func TestUIActionScopeV643(t *testing.T) {
	for _, mut := range []func(*UIActionScope){func(s *UIActionScope) { s.Owner = Ownership{} }, func(s *UIActionScope) { s.IntentID = 0 }, func(s *UIActionScope) { s.Owner.TaskID = "01" }, func(s *UIActionScope) { s.Owner.ProxyPort = 8080 }, func(s *UIActionScope) { s.Owner.TargetOrigin = "http://host.docker.internal:5101/api" }, func(s *UIActionScope) { s.BrowserSession = "session-user-worker-i42" }, func(s *UIActionScope) { s.BrowserSession = "session-admin-" }} {
		s := actionScopeV643()
		mut(&s)
		if _, e := NewUIActionDeclaration(s, []byte(actionFixtureV643)); e == nil {
			t.Fatal("accepted invalid scope")
		}
	}
}
