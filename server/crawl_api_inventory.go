package server

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"path/filepath"
	"strconv"
	"time"

	"github.com/Autumn-27/artex/agent"
	"github.com/Autumn-27/artex/internal/apiinventory"
)

// Operator-only read model; routes are registered inside the existing JWT mux.
// No per-project operator RBAC is introduced here. Explicit task selection is
// required; never resolve the active task, accept client ownership or replay.
const inventoryReadLimitV647 = 2000

var inventorySlotsV647 = make(chan struct{}, 2)

type inventoryQueryV647 struct {
	ids           []int64
	filter        apiinventory.InventoryFilter
	offset, limit int
	id            string
}

func parseInventoryV647(q url.Values, mode string) (inventoryQueryV647, error) {
	out := inventoryQueryV647{limit: 50}
	bad := errors.New("invalid inventory query")
	allowed := map[string]bool{"task_id": true, "project": true, "origin": true, "account": true, "role": true, "method": true, "q": true, "trigger": true, "offset": true, "limit": true, "id": true}
	for k, v := range q {
		if !allowed[k] || len(v) == 0 || (k != "task_id" && len(v) != 1) {
			return out, bad
		}
		for _, s := range v {
			if len(s) > 256 {
				return out, bad
			}
		}
	}
	if mode == "export" && (q.Has("offset") || q.Has("limit")) {
		return out, bad
	}
	if len(q["task_id"]) < 1 || len(q["task_id"]) > 8 {
		return out, bad
	}
	seen := map[int64]bool{}
	for _, s := range q["task_id"] {
		n, e := strconv.ParseInt(s, 10, 64)
		if e != nil || n <= 0 || strconv.FormatInt(n, 10) != s || seen[n] {
			return out, bad
		}
		seen[n] = true
		out.ids = append(out.ids, n)
	}
	for k, dst := range map[string]*int{"offset": &out.offset, "limit": &out.limit} {
		if q.Has(k) {
			n, e := strconv.Atoi(q.Get(k))
			if e != nil || n < 0 || n > 16000 {
				return out, bad
			}
			*dst = n
		}
	}
	if out.limit < 1 || out.limit > 100 {
		return out, bad
	}
	out.id = q.Get("id")
	if mode == "detail" {
		if len(out.id) != 64 {
			return out, bad
		}
		for _, c := range out.id {
			if !(c >= '0' && c <= '9' || c >= 'a' && c <= 'f') {
				return out, bad
			}
		}
	} else if q.Has("id") {
		return out, bad
	}
	out.filter = apiinventory.InventoryFilter{Project: q.Get("project"), Origin: q.Get("origin"), Account: q.Get("account"), Role: q.Get("role"), Method: q.Get("method"), Search: q.Get("q"), Trigger: q.Get("trigger")}
	return out, nil
}
func terminalInventoryV647(t *Task) bool {
	if t == nil {
		return false
	}
	s := t.lifecycleSnapshot()
	return s.CompletedAt > 0 && !s.Queued && !s.Paused && (s.Status == "done" || s.Status == "failed" || s.Status == "timeout")
}
func (s *Server) loadInventoryV647(ctx context.Context, q inventoryQueryV647) (apiinventory.ProjectInventory, error) {
	var zero apiinventory.ProjectInventory
	bad := errors.New("selected tasks unavailable or inventory incomplete")
	if s.m == nil || s.m.Traffic() == nil {
		return zero, bad
	}
	owners := make([]apiinventory.Ownership, 0, len(q.ids))
	tasks := make([]*Task, 0, len(q.ids))
	for _, n := range q.ids {
		id := strconv.FormatInt(n, 10)
		t, ok := s.m.Task(id)
		if !ok || !terminalInventoryV647(t) {
			return zero, bad
		}
		// Reuse the server-owned managed identity resolver. Only the task selector
		// originates from the operator; role/account/session never come from HTTP.
		scope, e := s.m.resolveAgentTrafficScope(agent.WithRunInfo(ctx, agent.RunInfo{TaskID: n}))
		if e != nil || scope == nil || scope.TaskID != id {
			return zero, bad
		}
		o := apiinventory.Ownership{ProjectID: scope.ProjectID, TaskID: scope.TaskID, SessionID: scope.SessionID, AccountTag: scope.AccountTag, RoleTag: scope.RoleTag, ProxyPort: scope.ProxyPort, TargetOrigin: scope.TargetOrigin}
		if len(owners) > 0 && (o.ProjectID != owners[0].ProjectID || o.TargetOrigin != owners[0].TargetOrigin) {
			return zero, bad
		}
		if q.filter.Project != "" && q.filter.Project != o.ProjectID || q.filter.Origin != "" && q.filter.Origin != o.TargetOrigin {
			return zero, bad
		}
		owners = append(owners, o)
		tasks = append(tasks, t)
	}
	snapshots := make([]apiinventory.TriggerSnapshot, 0, len(owners))
	for i, o := range owners {
		if ctx.Err() != nil || !terminalInventoryV647(tasks[i]) {
			return zero, bad
		}
		snap, e := s.m.Traffic().ManagedTriggerInventory(ctx, filepath.Join(s.m.dir, apiinventory.UIActionStoreDir), o, inventoryReadLimitV647, nil)
		if e != nil {
			return zero, bad
		}
		snapshots = append(snapshots, snap)
	}
	for i, t := range tasks {
		current, ok := s.m.Task(owners[i].TaskID)
		if !ok || current != t || !terminalInventoryV647(t) {
			return zero, bad
		}
	}
	if ctx.Err() != nil {
		return zero, bad
	}
	return apiinventory.MergeProjectInventory(snapshots, q.filter)
}
func (s *Server) getAPIInventoryV647(w http.ResponseWriter, r *http.Request) {
	s.serveInventoryV647(w, r, "list")
}
func (s *Server) getAPIInventoryDetailV647(w http.ResponseWriter, r *http.Request) {
	s.serveInventoryV647(w, r, "detail")
}
func (s *Server) getAPIInventoryStatsV647(w http.ResponseWriter, r *http.Request) {
	s.serveInventoryV647(w, r, "stats")
}
func (s *Server) getAPIInventoryExportV649(w http.ResponseWriter, r *http.Request) {
	s.serveInventoryV647(w, r, "export")
}
func (s *Server) serveInventoryV647(w http.ResponseWriter, r *http.Request, mode string) {
	w.Header().Set("Cache-Control", "no-store")
	q, e := url.ParseQuery(r.URL.RawQuery)
	if e != nil || len(r.URL.RawQuery) > 8192 {
		writeErr(w, 400, "invalid inventory query")
		return
	}
	query, e := parseInventoryV647(q, mode)
	if e != nil {
		writeErr(w, 400, e.Error())
		return
	}
	select {
	case inventorySlotsV647 <- struct{}{}:
		defer func() { <-inventorySlotsV647 }()
	default:
		writeErr(w, 503, "inventory busy")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 15*time.Second)
	defer cancel()
	inv, e := s.loadInventoryV647(ctx, query)
	if e != nil {
		writeErr(w, 409, "selected tasks unavailable or inventory incomplete")
		return
	}
	result, ok := inventoryResponseV647(inv, query, mode)
	if !ok {
		writeErr(w, 404, "endpoint not found in selected scope")
		return
	}
	// Limit the serialized response; return explicit error, not partial evidence.
	raw, e := json.Marshal(result)
	if e != nil || len(raw) > 8<<20 {
		if mode == "export" {
			writeErr(w, 413, "inventory export too large; narrow tasks or filters")
		} else {
			writeErr(w, 413, "inventory response too large; reduce page size")
		}
		return
	}
	if mode == "export" {
		w.Header().Set("Content-Disposition", `attachment; filename="artex-api-inventory.json"`)
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(200)
	_, _ = w.Write(raw)
}
func inventoryPageV647(n, offset, limit int) (int, int) {
	if offset > n {
		offset = n
	}
	end := offset + limit
	if end > n {
		end = n
	}
	return offset, end
}
func inventoryResponseV647(inv apiinventory.ProjectInventory, q inventoryQueryV647, mode string) (map[string]any, bool) {
	out := map[string]any{"project_id": inv.ProjectID, "origin": inv.Origin, "link_status": "candidate_only", "snapshot_consistency": "non_transactional_terminal_tasks", "stats": inv.Stats}
	if mode == "export" {
		ids := make([]string, 0, len(q.ids))
		for _, n := range q.ids {
			ids = append(ids, strconv.FormatInt(n, 10))
		}
		out["schema_version"] = "artex.api-inventory.v1"
		out["generated_at"] = time.Now().UTC().Format(time.RFC3339Nano)
		out["selected_task_ids"] = ids
		out["filters"] = map[string]string{"project": q.filter.Project, "origin": q.filter.Origin, "account": q.filter.Account, "role": q.filter.Role, "method": q.filter.Method, "q": q.filter.Search, "trigger": q.filter.Trigger}
		out["endpoints"] = inv.Endpoints
		out["total"] = len(inv.Endpoints)
		out["evidence_policy"] = "metadata_only_review_sensitive_paths_and_labels"
		return out, true
	}
	if mode == "stats" {
		return out, true
	}
	if mode == "detail" {
		for _, ep := range inv.Endpoints {
			if ep.ID == q.id {
				a, b := inventoryPageV647(len(ep.Evidence), q.offset, q.limit)
				out["endpoint"] = ep.InventorySummary
				out["evidence"] = ep.Evidence[a:b]
				out["total"] = len(ep.Evidence)
				out["offset"] = a
				out["limit"] = q.limit
				return out, true
			}
		}
		return nil, false
	}
	a, b := inventoryPageV647(len(inv.Endpoints), q.offset, q.limit)
	rows := make([]apiinventory.InventorySummary, 0, b-a)
	for _, ep := range inv.Endpoints[a:b] {
		rows = append(rows, ep.InventorySummary)
	}
	out["items"] = rows
	out["total"] = len(inv.Endpoints)
	out["offset"] = a
	out["limit"] = q.limit
	return out, true
}
