package server

import (
	"encoding/json"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"github.com/Autumn-27/artex/internal/apiinventory"
)

func TestInventoryExportQueryV649(t *testing.T) {
	for _, raw := range []string{"", "task_id=1&offset=0", "task_id=1&limit=10", "task_id=1&id=abc", "task_id=1&task_id=1", "task_id=1&session_id=foreign"} {
		q, _ := url.ParseQuery(raw)
		if _, err := parseInventoryV647(q, "export"); err == nil {
			t.Fatal("accepted invalid export query", raw)
		}
	}
	q, _ := url.ParseQuery("task_id=1&task_id=9223372036854775807&role=user&trigger=View+Detail")
	parsed, err := parseInventoryV647(q, "export")
	if err != nil || len(parsed.ids) != 2 || parsed.filter.Role != "user" || parsed.filter.Trigger != "View Detail" {
		t.Fatal(parsed, err)
	}
	s := &Server{}
	w := httptest.NewRecorder()
	s.getAPIInventoryExportV649(w, httptest.NewRequest("GET", "/api/api-inventory/export?task_id=1&offset=0", nil))
	if w.Code != 400 || w.Header().Get("Content-Disposition") != "" {
		t.Fatal(w.Code)
	}
}

func TestInventoryExportResponseV649(t *testing.T) {
	inv := apiinventory.ProjectInventory{ProjectID: "p", Origin: "http://host.docker.internal:5000", Endpoints: []apiinventory.ProjectEndpoint{
		{InventorySummary: apiinventory.InventorySummary{ID: "a", Hits: 2}, Evidence: []apiinventory.InventoryEvidence{{Observation: apiinventory.Observation{TrafficID: "r1", QueryNames: []string{"id"}}, Triggers: []apiinventory.InventoryTrigger{{ActionID: "a1", TrafficID: "r1", Name: "View Detail", Status: "candidate"}}}, {Observation: apiinventory.Observation{TrafficID: "r2"}}}},
		{InventorySummary: apiinventory.InventorySummary{ID: "b", Hits: 1}, Evidence: []apiinventory.InventoryEvidence{{Observation: apiinventory.Observation{TrafficID: "r3"}}}},
	}}
	q := inventoryQueryV647{ids: []int64{1, 9223372036854775807}, limit: 1, filter: apiinventory.InventoryFilter{Role: "user"}}
	r, ok := inventoryResponseV647(inv, q, "export")
	if !ok || r["schema_version"] != "artex.api-inventory.v1" || r["link_status"] != "candidate_only" || r["total"] != 2 || r["selected_task_ids"].([]string)[1] != "9223372036854775807" {
		t.Fatal(r)
	}
	eps := r["endpoints"].([]apiinventory.ProjectEndpoint)
	if len(eps) != 2 || len(eps[0].Evidence) != 2 || len(eps[1].Evidence) != 1 {
		t.Fatal("truncated export")
	}
	raw, err := json.Marshal(r)
	if err != nil {
		t.Fatal(err)
	}
	for _, wanted := range []string{`"traffic_id":"r1"`, `"trigger_name":"View Detail"`, `"query_names":["id"]`, `"role":"user"`} {
		if !strings.Contains(string(raw), wanted) {
			t.Fatal("missing", wanted)
		}
	}
	for _, unwanted := range []string{`"headers":`, `"body":`, `"raw_url":`, `"password":`, `"offset":`, `"limit":`} {
		if strings.Contains(string(raw), unwanted) {
			t.Fatal("unexpected", unwanted)
		}
	}
}
