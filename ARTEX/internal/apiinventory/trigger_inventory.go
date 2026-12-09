package apiinventory

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// TriggerSnapshot is scoped to one trusted task owner, not an authorization
// boundary. Cross-task merging is a later operator-level operation.
type TriggerSnapshot struct {
	Owner               Ownership       `json:"owner"`
	Inventory           Inventory       `json:"inventory"`
	Actions             []TriggerAction `json:"actions"`
	Links               []TriggerLink   `json:"links"`
	MissingObservations int             `json:"missing_observations"`
}
type TriggerAction struct {
	UIActionDeclaration
	ObservationStatus string `json:"observation_status"`
}
type TriggerLink struct {
	RequestCorrelation
	Endpoint *InventoryKey `json:"endpoint,omitempty"`
}

const maxTriggerStoreBytes = 64 << 20

var errTriggerStore = errors.New("invalid or incomplete trigger store snapshot")

// Read only the exact bytes published by the protected server-side writers.
// Reject unexpected layout, permissions, corrupt files and oversized input.
func readTriggerRecord(path string, dst any, limit int64, budget *int64) error {
	st, e := os.Lstat(path)
	if e != nil || !st.Mode().IsRegular() || st.Mode().Perm() != 0600 || st.Size() > limit || st.Size() > *budget {
		return errTriggerStore
	}
	f, e := os.Open(path)
	if e != nil {
		return errTriggerStore
	}
	defer f.Close()
	fst, e := f.Stat()
	if e != nil || !os.SameFile(st, fst) || !fst.Mode().IsRegular() || fst.Mode().Perm() != 0600 {
		return errTriggerStore
	}
	b, e := io.ReadAll(io.LimitReader(f, limit+1))
	if e != nil || int64(len(b)) > limit || int64(len(b)) > *budget {
		return errTriggerStore
	}
	if json.Unmarshal(b, dst) != nil {
		return errTriggerStore
	}
	canonical, e := json.Marshal(dst)
	if e != nil || !bytes.Equal(b, canonical) {
		return errTriggerStore
	}
	*budget -= int64(len(b))
	return nil
}

// Read all declarations and observations for every worker of one owner, under
// the same process lock as the writers. Never silently skip an orphan or a
// different owner inside the same task directory. A missing task is empty.
// Protected root/ancestor ownership is a prerequisite supplied by the server.
func LoadTriggerActions(root string, owner Ownership) ([]TriggerAction, []CorrelationInput, error) {
	probe, e := BuildObservation(Input{TrafficID: "scope-validation", URL: owner.TargetOrigin + "/", Method: "GET", Owner: owner})
	if e != nil || probe.Owner != owner {
		return nil, nil, errTriggerStore
	}
	actionStoreMu.Lock()
	defer actionStoreMu.Unlock()
	if !privateActionDir(root) {
		return nil, nil, errTriggerStore
	}
	actions := []TriggerAction{}
	pairs := []CorrelationInput{}
	dir := filepath.Join(root, owner.TaskID)
	if _, e = os.Lstat(dir); os.IsNotExist(e) {
		return actions, pairs, nil
	}
	if !privateActionDir(dir) {
		return nil, nil, errTriggerStore
	}
	entries, e := os.ReadDir(dir)
	if e != nil || len(entries) > maxActionsPerTask+1 {
		return nil, nil, errTriggerStore
	}
	ids := map[string]int{}
	budget := int64(maxTriggerStoreBytes)
	hasObs := false
	for _, entry := range entries {
		name := entry.Name()
		if name == "observations" {
			if !privateActionDir(filepath.Join(dir, name)) {
				return nil, nil, errTriggerStore
			}
			hasObs = true
			continue
		}
		id := strings.TrimSuffix(name, ".json")
		if name != id+".json" || !actionIDPattern.MatchString(id) || len(actions) >= maxActionsPerTask {
			return nil, nil, errTriggerStore
		}
		var a UIActionDeclaration
		if readTriggerRecord(filepath.Join(dir, name), &a, 32768, &budget) != nil || a.ActionID != id || a.Scope.Owner != owner || validateUIActionScope(a.Scope) != nil || a.Status != "declared" || a.DeclaredAtMS <= 0 || a.DeclaredAtMS > maxCorrelationMS {
			return nil, nil, errTriggerStore
		}
		raw, e := json.Marshal(a.UIActionDraft)
		if e != nil {
			return nil, nil, errTriggerStore
		}
		if _, e = DecodeUIActionDraft(raw); e != nil {
			return nil, nil, errTriggerStore
		}
		ids[id] = len(actions)
		actions = append(actions, TriggerAction{a, "missing"})
	}
	if hasObs {
		obsDir := filepath.Join(dir, "observations")
		obs, e := os.ReadDir(obsDir)
		if e != nil || len(obs) > len(actions) {
			return nil, nil, errTriggerStore
		}
		for _, entry := range obs {
			name := entry.Name()
			id := strings.TrimSuffix(name, ".json")
			i, ok := ids[id]
			if !ok || name != id+".json" {
				return nil, nil, errTriggerStore
			}
			var rec UIObservationRecord
			if readTriggerRecord(filepath.Join(obsDir, name), &rec, maxObservationBytes+4096, &budget) != nil || rec.Scope != actions[i].Scope || rec.Observation.ActionID != id {
				return nil, nil, errTriggerStore
			}
			actions[i].ObservationStatus = "unverified"
			pairs = append(pairs, CorrelationInput{actions[i].UIActionDeclaration, rec})
		}
	}
	return actions, pairs, nil
}

// Derive the inventory and links from one complete scoped metadata read.
// No raw URL, query values, headers or bodies are emitted by this projection.
// Candidate links never become verified. Missing declarations' observations
// can conceal competing requests, so downgrade candidates conservatively.
func BuildTriggerInventory(root string, owner Ownership, inputs []Input, reviewed []ReviewedRoute) (TriggerSnapshot, error) {
	var zero TriggerSnapshot
	if len(inputs) > 100000 {
		return zero, errTriggerStore
	}
	for _, in := range inputs {
		if in.Owner != owner {
			return zero, errTriggerStore
		}
	}
	actions, pairs, e := LoadTriggerActions(root, owner)
	if e != nil {
		return zero, e
	}
	inv, e := Aggregate(inputs, reviewed)
	if e != nil {
		return zero, e
	}
	results, e := CorrelateUIRequests(pairs, inputs)
	if e != nil {
		return zero, e
	}
	out := TriggerSnapshot{Owner: owner, Inventory: inv, Actions: actions, Links: []TriggerLink{}}
	for _, a := range actions {
		if a.ObservationStatus == "missing" {
			out.MissingObservations++
		}
	}
	keys := map[string]InventoryKey{}
	for _, ep := range inv.Endpoints {
		for _, o := range ep.Observations {
			keys[o.TrafficID] = ep.Key
		}
	}
	for _, r := range results {
		link := TriggerLink{RequestCorrelation: r}
		if r.Status == "candidate" {
			if out.MissingObservations > 0 {
				link.Status = "unknown"
				link.Reason = "missing_competing_observation"
				link.CandidateTrafficID = ""
			} else {
				key, ok := keys[r.CandidateTrafficID]
				if !ok {
					return zero, errTriggerStore
				}
				link.Endpoint = &key
			}
		}
		out.Links = append(out.Links, link)
	}
	sort.Slice(out.Actions, func(i, j int) bool { return out.Actions[i].ActionID < out.Actions[j].ActionID })
	return out, nil
}
