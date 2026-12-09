package apiinventory

import (
	"encoding/json"
	"errors"
	"sort"
)

// CorrelationInput pairs server-stored records. Browser observations remain
// agent-reported; this module cannot prove that a UI action caused a request.
type CorrelationInput struct {
	Declaration UIActionDeclaration
	Record      UIObservationRecord
}

type RequestCorrelation struct {
	ActionID           string `json:"action_id"`
	Sequence           int    `json:"sequence"`
	Status             string `json:"status"` // candidate, ambiguous, unknown; never verified
	Reason             string `json:"reason"`
	CandidateTrafficID string `json:"candidate_traffic_id,omitempty"`
	CandidateCount     int    `json:"candidate_count"`
}

const correlationSlackMS int64 = 2000
const maxCorrelationMS int64 = 253402300799999 // upper bound: year 9999

type correlationKey struct {
	Owner        Ownership
	Method, Path string
}
type correlationEdge struct {
	Result   RequestCorrelation
	Only     int
	Eligible bool
}

// CorrelateUIRequests operates on a bounded, caller-supplied batch of managed
// traffic metadata and stored action/observation pairs. Include all competing
// worker observations in the batch, not just the selected action. A unique
// match is a candidate, not proof: traffic carries task/session ownership but
// no browser worker or per-request action ID. No writes, network or replay.
// The proxy timestamp is recording time in seconds, not request start time.
func CorrelateUIRequests(pairs []CorrelationInput, inputs []Input) ([]RequestCorrelation, error) {
	if len(pairs) > 4096 || len(inputs) > 100000 {
		return nil, errors.New("correlation batch limit exceeded")
	}
	buckets := map[correlationKey][]int{}
	traffic := make([]Observation, 0, len(inputs))
	ids := map[string]bool{}
	for _, in := range inputs {
		o, e := BuildObservation(in)
		if e != nil || in.Timestamp <= 0 || in.Timestamp > maxCorrelationMS/1000 || ids[in.TrafficID] {
			return nil, errors.New("invalid or duplicate traffic metadata")
		}
		ids[in.TrafficID] = true
		k := correlationKey{o.Owner, o.Key.Method, o.Key.Path}
		buckets[k] = append(buckets[k], len(traffic))
		traffic = append(traffic, o)
	}
	for _, idx := range buckets {
		sort.Slice(idx, func(i, j int) bool { return traffic[idx[i]].Timestamp < traffic[idx[j]].Timestamp })
	}
	seenActions := map[string]bool{}
	edges := []correlationEdge{}
	use := make([]int, len(traffic))
	comparisons := 0
	for _, pair := range pairs {
		a, rec := pair.Declaration, pair.Record
		raw, e := json.Marshal(rec.Observation)
		if e != nil {
			return nil, errors.New("invalid stored observation")
		}
		o, e := DecodeUIBrowserObservation(raw)
		draft, de := json.Marshal(a.UIActionDraft)
		if de != nil {
			return nil, errors.New("invalid stored declaration")
		}
		_, de = DecodeUIActionDraft(draft)
		if e != nil || de != nil || validateUIActionScope(a.Scope) != nil || a.Scope != rec.Scope || a.ActionID != o.ActionID || a.Status != "declared" || a.ActionType != o.ActionType || o.BrowserSession != a.Scope.BrowserSession || o.TargetOrigin != a.Scope.Owner.TargetOrigin || seenActions[a.ActionID] || a.DeclaredAtMS <= 0 || rec.ReceivedAtMS < a.DeclaredAtMS || rec.ReceivedAtMS > maxCorrelationMS || rec.ReceivedAtMS-a.DeclaredAtMS > maxObservationAgeMS {
			return nil, errors.New("invalid or duplicate action pair")
		}
		seenActions[a.ActionID] = true
		if o.StartedAtMS != nil && (*o.StartedAtMS < a.DeclaredAtMS-correlationSlackMS || *o.EndedAtMS > rec.ReceivedAtMS+correlationSlackMS || *o.EndedAtMS > maxCorrelationMS) {
			return nil, errors.New("invalid action time window")
		}
		if len(edges)+len(o.Requests) > 20000 {
			return nil, errors.New("correlation request limit exceeded")
		}
		for _, r := range o.Requests {
			edge := correlationEdge{Result: RequestCorrelation{ActionID: a.ActionID, Sequence: r.Sequence, Status: "unknown", Reason: "no_scoped_traffic"}, Only: -1}
			// Even incomplete/failed observations participate in ambiguity detection.
			// Status is intentionally NOT used to narrow competitors.
			edge.Eligible = o.ActionStatus == "completed" && o.DroppedRequests == 0 && o.OutOfScopeRequests == 0 && !r.Failed && r.Status != nil && r.Phase == "action" && r.ObservedAtMS <= *o.ActionEndedAtMS
			idx := buckets[correlationKey{a.Scope.Owner, r.Method, r.Path}]
			lo := (r.ObservedAtMS - correlationSlackMS) / 1000
			hi := (*o.EndedAtMS + correlationSlackMS) / 1000
			start := sort.Search(len(idx), func(i int) bool { return traffic[idx[i]].Timestamp >= lo })
			for _, n := range idx[start:] {
				if traffic[n].Timestamp > hi {
					break
				}
				comparisons++
				if comparisons > 1000000 {
					return nil, errors.New("correlation ambiguity budget exceeded")
				}
				edge.Result.CandidateCount++
				edge.Only = n
				use[n]++
			}
			if !edge.Eligible {
				edge.Result.Reason = "incomplete_failed_or_settle_observation"
			} else if edge.Result.CandidateCount > 1 {
				edge.Result.Status = "ambiguous"
				edge.Result.Reason = "multiple_scoped_traffic"
			} else if edge.Result.CandidateCount == 1 {
				t := traffic[edge.Only]
				if t.Rewritten {
					edge.Eligible = false
					edge.Result.Reason = "rewritten_traffic"
				} else if t.Status != *r.Status {
					edge.Eligible = false
					edge.Result.Reason = "status_mismatch"
				}
			}
			edges = append(edges, edge)
		}
	}
	out := make([]RequestCorrelation, 0, len(edges))
	for _, edge := range edges {
		r := edge.Result
		if edge.Eligible && r.CandidateCount == 1 {
			if use[edge.Only] > 1 {
				r.Status = "ambiguous"
				r.Reason = "competing_observations"
			} else {
				r.Status = "candidate"
				r.Reason = "unique_scoped_metadata_match_unverified"
				r.CandidateTrafficID = traffic[edge.Only].TrafficID
			}
		}
		out = append(out, r)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].ActionID != out[j].ActionID {
			return out[i].ActionID < out[j].ActionID
		}
		return out[i].Sequence < out[j].Sequence
	})
	return out, nil
}
