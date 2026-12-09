package apiinventory

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"sort"
	"strings"
)

// InventoryFilter is applied after complete per-owner correlation. It must
// never narrow the competing traffic supplied to CorrelateUIRequests.
type InventoryFilter struct{ Project, Origin, Account, Role, Method, Search, Trigger string }
type InventoryTrigger struct {
	ActionID   string   `json:"action_id"`
	TrafficID  string   `json:"traffic_id"`
	Name       string   `json:"trigger_name"`
	Path       []string `json:"trigger_path"`
	ActionType string   `json:"action_type"`
	Status     string   `json:"status"`
}
type InventoryEvidence struct {
	Observation
	Triggers []InventoryTrigger `json:"triggers"`
}
type InventorySummary struct {
	ID             string             `json:"id"`
	Key            InventoryKey       `json:"key"`
	Hits           int                `json:"hits"`
	Accounts       []string           `json:"accounts"`
	Roles          []string           `json:"roles"`
	TaskIDs        []string           `json:"task_ids"`
	QueryNames     []string           `json:"query_names"`
	StatusCounts   map[int]int        `json:"status_counts"`
	CandidateLinks int                `json:"candidate_links"`
	TriggerPreview []InventoryTrigger `json:"trigger_preview"`
	FirstSeen      int64              `json:"first_seen"`
	LastSeen       int64              `json:"last_seen"`
}
type ProjectEndpoint struct {
	InventorySummary
	Evidence []InventoryEvidence `json:"evidence"`
}
type ProjectInventoryStats struct {
	UniqueAPIs        int      `json:"unique_apis"`
	Requests          int      `json:"requests"`
	CandidateLinks    int      `json:"candidate_links"`
	APIsWithCandidate int      `json:"apis_with_candidate"`
	Accounts          []string `json:"accounts"`
	Roles             []string `json:"roles"`
}
type ProjectInventory struct {
	ProjectID string                `json:"project_id"`
	Origin    string                `json:"origin"`
	Endpoints []ProjectEndpoint     `json:"endpoints"`
	Stats     ProjectInventoryStats `json:"stats"`
}

func inventoryID(key InventoryKey) string {
	b, _ := json.Marshal(key)
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}
func inventorySet(m map[string]bool) []string {
	a := make([]string, 0, len(m))
	for k := range m {
		a = append(a, k)
	}
	sort.Strings(a)
	return a
}
func inventoryContains(s, q string) bool {
	return strings.Contains(strings.ToLower(s), strings.ToLower(q))
}

// MergeProjectInventory accepts only server-loaded complete snapshots for
// explicit tasks of one project and origin. Links remain candidates. No raw
// URLs or query values, headers, bodies or credentials are fetched here.
// This is a derived, non-transactional view of terminal task snapshots.
func MergeProjectInventory(snapshots []TriggerSnapshot, f InventoryFilter) (ProjectInventory, error) {
	out := ProjectInventory{Endpoints: []ProjectEndpoint{}, Stats: ProjectInventoryStats{Accounts: []string{}, Roles: []string{}}}
	bad := errors.New("invalid or conflicting project inventory")
	if len(snapshots) == 0 || len(snapshots) > 8 {
		return ProjectInventory{}, bad
	}
	out.ProjectID = snapshots[0].Owner.ProjectID
	out.Origin = snapshots[0].Owner.TargetOrigin
	if (f.Project != "" && f.Project != out.ProjectID) || (f.Origin != "" && f.Origin != out.Origin) {
		return ProjectInventory{}, bad
	}
	tasks := map[string]bool{}
	ids := map[string]bool{}
	actionIDs := map[string]bool{}
	groups := map[InventoryKey][]InventoryEvidence{}
	total := 0
	for _, snap := range snapshots {
		owner := snap.Owner
		if owner.ProjectID != out.ProjectID || owner.TargetOrigin != out.Origin || tasks[owner.TaskID] {
			return ProjectInventory{}, bad
		}
		tasks[owner.TaskID] = true
		obs := map[string]InventoryKey{}
		actions := map[string]TriggerAction{}
		links := map[string][]InventoryTrigger{}
		for _, a := range snap.Actions {
			if a.Scope.Owner != owner || a.ActionID == "" || actionIDs[a.ActionID] {
				return ProjectInventory{}, bad
			}
			actionIDs[a.ActionID] = true
			actions[a.ActionID] = a
		}
		for _, ep := range snap.Inventory.Endpoints {
			if ep.Key.ProjectID != out.ProjectID || ep.Key.Origin != out.Origin {
				return ProjectInventory{}, bad
			}
			for _, o := range ep.Observations {
				total++
				if total > 16000 || o.Owner != owner || o.Key.ProjectID != out.ProjectID || o.Key.Origin != out.Origin || o.Key.Method != ep.Key.Method || ids[o.TrafficID] || o.TrafficID == "" {
					return ProjectInventory{}, bad
				}
				ids[o.TrafficID] = true
				obs[o.TrafficID] = ep.Key
			}
		}
		linked := map[string]bool{}
		for _, l := range snap.Links {
			if l.Status != "candidate" {
				if l.Status != "unknown" && l.Status != "ambiguous" {
					return ProjectInventory{}, bad
				}
				continue
			}
			a, ok := actions[l.ActionID]
			k, found := obs[l.CandidateTrafficID]
			if !ok || !found || l.Endpoint == nil || *l.Endpoint != k || a.ObservationStatus != "unverified" || linked[l.CandidateTrafficID] {
				return ProjectInventory{}, bad
			}
			linked[l.CandidateTrafficID] = true
			links[l.CandidateTrafficID] = append(links[l.CandidateTrafficID], InventoryTrigger{a.ActionID, l.CandidateTrafficID, a.TriggerName, a.TriggerPath, a.ActionType, "candidate"})
		}
		if (f.Account != "" && owner.AccountTag != f.Account) || (f.Role != "" && owner.RoleTag != f.Role) {
			continue
		}
		for _, ep := range snap.Inventory.Endpoints {
			if f.Method != "" && ep.Key.Method != f.Method {
				continue
			}
			for _, o := range ep.Observations {
				tt := links[o.TrafficID]
				if tt == nil {
					tt = []InventoryTrigger{}
				}
				if len(tt) > 0 {
					o.TriggerStatus = "candidate"
				}
				groups[ep.Key] = append(groups[ep.Key], InventoryEvidence{o, tt})
			}
		}
	}
	accounts, roles := map[string]bool{}, map[string]bool{}
	for k, evidence := range groups {
		api, search, trigger := false, f.Search == "" || inventoryContains(k.Path, f.Search), f.Trigger == ""
		for _, e := range evidence {
			api = api || e.Class == APICandidate
			for _, t := range e.Triggers {
				s := t.Name + " " + strings.Join(t.Path, " > ")
				search = search || inventoryContains(s, f.Search)
				trigger = trigger || inventoryContains(s, f.Trigger)
			}
		}
		if !api || !search || !trigger {
			continue
		}
		sort.Slice(evidence, func(i, j int) bool {
			a, b := evidence[i], evidence[j]
			if a.Timestamp != b.Timestamp {
				return a.Timestamp < b.Timestamp
			}
			return a.TrafficID < b.TrafficID
		})
		a, r, ts, q := map[string]bool{}, map[string]bool{}, map[string]bool{}, map[string]bool{}
		s := InventorySummary{ID: inventoryID(k), Key: k, Hits: len(evidence), StatusCounts: map[int]int{}, TriggerPreview: []InventoryTrigger{}, FirstSeen: evidence[0].Timestamp, LastSeen: evidence[len(evidence)-1].Timestamp}
		for _, e := range evidence {
			a[e.Owner.AccountTag] = true
			r[e.Owner.RoleTag] = true
			ts[e.Owner.TaskID] = true
			accounts[e.Owner.AccountTag] = true
			roles[e.Owner.RoleTag] = true
			s.StatusCounts[e.Status]++
			s.CandidateLinks += len(e.Triggers)
			for _, tr := range e.Triggers {
				if len(s.TriggerPreview) < 3 {
					s.TriggerPreview = append(s.TriggerPreview, tr)
				}
			}
			for _, n := range e.QueryNames {
				q[n] = true
			}
		}
		s.Accounts = inventorySet(a)
		s.Roles = inventorySet(r)
		s.TaskIDs = inventorySet(ts)
		s.QueryNames = inventorySet(q)
		out.Endpoints = append(out.Endpoints, ProjectEndpoint{s, evidence})
		out.Stats.Requests += s.Hits
		out.Stats.CandidateLinks += s.CandidateLinks
		if s.CandidateLinks > 0 {
			out.Stats.APIsWithCandidate++
		}
	}
	sort.Slice(out.Endpoints, func(i, j int) bool {
		a, b := out.Endpoints[i].Key, out.Endpoints[j].Key
		if a.Method != b.Method {
			return a.Method < b.Method
		}
		if a.Path != b.Path {
			return a.Path < b.Path
		}
		return a.Mode < b.Mode
	})
	out.Stats.UniqueAPIs = len(out.Endpoints)
	out.Stats.Accounts = inventorySet(accounts)
	out.Stats.Roles = inventorySet(roles)
	return out, nil
}
