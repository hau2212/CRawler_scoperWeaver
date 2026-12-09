package server

import (
	"github.com/Autumn-27/artex/internal/apiinventory"
	"net/http/httptest"
	"net/url"
	"testing"
)

func TestInventoryQueryV647(t *testing.T) {
	for _, raw := range []string{"", "task_id=active", "task_id=01", "task_id=1&task_id=1", "task_id=1&session_id=bad", "task_id=1&limit=0", "task_id=1&role=a&role=b"} {
		q, _ := url.ParseQuery(raw)
		if _, e := parseInventoryV647(q, "list"); e == nil {
			t.Fatal("accepted invalid query", raw)
		}
	}
	q, _ := url.ParseQuery("task_id=1&task_id=2&role=user&limit=10")
	v, e := parseInventoryV647(q, "list")
	if e != nil || len(v.ids) != 2 || v.filter.Role != "user" || v.limit != 10 {
		t.Fatal(v, e)
	}
	s := &Server{}
	w := httptest.NewRecorder()
	s.getAPIInventoryV647(w, httptest.NewRequest("GET", "/api/api-inventory", nil))
	if w.Code != 400 {
		t.Fatal(w.Code)
	}
}
func TestInventoryResponseV647(t *testing.T) {
	inv := apiinventory.ProjectInventory{Endpoints: []apiinventory.ProjectEndpoint{{InventorySummary: apiinventory.InventorySummary{ID: "x"}, Evidence: []apiinventory.InventoryEvidence{{}, {}}}}}
	q := inventoryQueryV647{limit: 1, id: "x"}
	r, ok := inventoryResponseV647(inv, q, "detail")
	if !ok || len(r["evidence"].([]apiinventory.InventoryEvidence)) != 1 || r["total"] != 2 {
		t.Fatal(r)
	}
	q.id = "missing"
	if _, ok = inventoryResponseV647(inv, q, "detail"); ok {
		t.Fatal("wrong endpoint")
	}
	r, ok = inventoryResponseV647(inv, q, "list")
	if !ok || len(r["items"].([]apiinventory.InventorySummary)) != 1 {
		t.Fatal(r)
	}
	if _, ok = r["evidence"]; ok {
		t.Fatal("list leaked detail")
	}
}
