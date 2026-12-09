package traffic

import (
	"context"
	"testing"
	"time"

	"github.com/Autumn-27/artex/internal/apiinventory"
)

func inventoryOwnerV645B() apiinventory.Ownership {
	return apiinventory.Ownership{ProjectID: "p1", TaskID: "13", SessionID: "s1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8081, TargetOrigin: "http://host.docker.internal:5101"}
}

func inventorySeedV645B(t *testing.T, tr *Traffic, id string, ts int64, o apiinventory.Ownership, path string) {
	t.Helper()
	_, err := tr.DB().Exec(`INSERT INTO exchanges(id,ts,host,method,url_template,url,status,content_type,req_len,resp_len,path,crawl_project_id,crawl_task_id,crawl_session_id,crawl_account_tag,crawl_role_tag,crawl_proxy_port,crawl_target_origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`, id, ts, "host.docker.internal", "GET", path, o.TargetOrigin+path, 200, "application/json", 0, 0, "", o.ProjectID, o.TaskID, o.SessionID, o.AccountTag, o.RoleTag, o.ProxyPort, o.TargetOrigin)
	if err != nil {
		t.Fatal(err)
	}
}

func TestManagedInventoryInputsV645B(t *testing.T) {
	tr, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	o := inventoryOwnerV645B()
	inventorySeedV645B(t, tr, "b", 10, o, "/api/products?page=2")
	inventorySeedV645B(t, tr, "a", 10, o, "/api/products?page=1")
	others := []apiinventory.Ownership{o, o, o, o, o, o, o}
	others[0].ProjectID = "p2"
	others[1].TaskID = "14"
	others[2].SessionID = "s2"
	others[3].AccountTag = "bob"
	others[4].RoleTag = "admin"
	others[5].ProxyPort = 8082
	others[6].TargetOrigin = "http://host.docker.internal:5102"
	for i, other := range others {
		inventorySeedV645B(t, tr, string(rune('c'+i)), 10, other, "/api/products")
	}
	if _, err = tr.DB().Exec(`INSERT INTO exchanges(id,ts,host,method,url,status) VALUES('legacy',10,'host.docker.internal','GET','http://host.docker.internal:5101/api/products',200)`); err != nil {
		t.Fatal(err)
	}
	got, err := tr.ManagedInventoryInputs(context.Background(), o, 2)
	if err != nil || len(got) != 2 || got[0].TrafficID != "a" || got[1].TrafficID != "b" || got[0].Owner != o || got[0].URL != o.TargetOrigin+"/api/products?page=1" {
		t.Fatal("scope or ordering mismatch", err)
	}
	if got, err = tr.ManagedInventoryInputs(context.Background(), o, 1); err == nil || got != nil {
		t.Fatal("partial result accepted")
	}
	if got, err = tr.ManagedInventoryInputs(context.Background(), apiinventory.Ownership{}, 2); err == nil || got != nil {
		t.Fatal("unscoped read accepted")
	}
	empty := o
	empty.TaskID = "999"
	if got, err = tr.ManagedInventoryInputs(context.Background(), empty, 2); err != nil || len(got) != 0 {
		t.Fatal("empty scope", err)
	}
	var count int
	if err = tr.DB().QueryRow(`SELECT COUNT(*) FROM exchanges`).Scan(&count); err != nil || count != 10 {
		t.Fatal("traffic changed", err, count)
	}
	if _, err = tr.DB().Exec(`UPDATE exchanges SET url='http://host.docker.internal:5102/api/products' WHERE id='a'`); err != nil {
		t.Fatal(err)
	}
	if got, err = tr.ManagedInventoryInputs(context.Background(), o, 2); err == nil || got != nil {
		t.Fatal("corrupt metadata accepted")
	}
}

func TestManagedInventoryCorrelationV645B(t *testing.T) {
	tr, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	o := inventoryOwnerV645B()
	scope := apiinventory.UIActionScope{Owner: o, IntentID: 42, BrowserSession: "s1-exp9-worker-i42"}
	a, err := apiinventory.NewUIActionDeclaration(scope, []byte(`{"trigger_name":"View Product","trigger_path":["Home","Products"],"action_type":"click"}`))
	if err != nil {
		t.Fatal(err)
	}
	ts := time.Now().UnixMilli()
	p := "/products"
	status := 200
	obs := apiinventory.UIBrowserObservation{Version: 1, Source: "agent_browser_observation", CorrelationStatus: "unverified", ActionID: a.ActionID, BrowserSession: scope.BrowserSession, TargetOrigin: o.TargetOrigin, ActionType: "click", ActionStatus: "completed", BeforePath: &p, AfterPath: &p, StartedAtMS: &ts, ActionEndedAtMS: &ts, EndedAtMS: &ts, Requests: []apiinventory.UIObservedRequest{{Sequence: 1, Method: "GET", Path: "/api/products", ResourceType: "xhr", ObservedAtMS: ts, Phase: "action", Status: &status}}}
	pair := apiinventory.CorrelationInput{Declaration: a, Record: apiinventory.UIObservationRecord{Scope: scope, ReceivedAtMS: ts, Observation: obs}}
	inventorySeedV645B(t, tr, "e1", ts/1000, o, "/api/products?page=1")
	other := o
	other.AccountTag = "bob"
	inventorySeedV645B(t, tr, "e2", ts/1000, other, "/api/products")
	got, err := tr.CorrelateManagedInventory(context.Background(), o, []apiinventory.CorrelationInput{pair}, 10)
	if err != nil || len(got) != 1 || got[0].Status != "candidate" || got[0].CandidateTrafficID != "e1" {
		t.Fatal(got, err)
	}
	inventorySeedV645B(t, tr, "e3", ts/1000, o, "/api/products?page=2")
	got, err = tr.CorrelateManagedInventory(context.Background(), o, []apiinventory.CorrelationInput{pair}, 10)
	if err != nil || len(got) != 1 || got[0].Status != "ambiguous" || got[0].CandidateTrafficID != "" {
		t.Fatal(got, err)
	}
	if got, err = tr.CorrelateManagedInventory(context.Background(), o, []apiinventory.CorrelationInput{pair}, 1); err == nil || got != nil {
		t.Fatal("truncated correlation accepted")
	}
	if got, err = tr.CorrelateManagedInventory(context.Background(), other, []apiinventory.CorrelationInput{pair}, 10); err == nil || got != nil {
		t.Fatal("cross-owner correlation accepted")
	}
}
