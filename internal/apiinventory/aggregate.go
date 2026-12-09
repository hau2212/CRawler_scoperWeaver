package apiinventory

import (
	"errors"
	"net/url"
	"reflect"
	"regexp"
	"sort"
	"strings"
)

// ReviewedRoute maps one explicitly reviewed exact route to a template.
// Rules are supplied by a trusted operator, not generated from untrusted URLs.
// No wildcard matching or guessing of IDs is performed.
type ReviewedRoute struct {
	Exact    EndpointKey `json:"exact"`
	Template string      `json:"template"`
}

type InventoryKey struct {
	EndpointKey
	Mode string `json:"normalization_mode"` // exact or reviewed
}

type Endpoint struct {
	Key          InventoryKey  `json:"key"`
	Hits         int           `json:"hits"`
	APICandidate bool          `json:"api_candidate"`
	FirstSeen    int64         `json:"first_seen"`
	LastSeen     int64         `json:"last_seen"`
	QueryNames   []string      `json:"query_names"`
	StatusCounts map[int]int   `json:"status_counts"`
	ClassCounts  map[Class]int `json:"class_counts"`
	Observations []Observation `json:"observations"`
}

type Inventory struct {
	InputCount      int        `json:"input_count"`
	UniqueTraffic   int        `json:"unique_traffic"`
	DuplicateInputs int        `json:"duplicate_inputs"`
	Endpoints       []Endpoint `json:"endpoints"`
}

var routeParam = regexp.MustCompile(`^\{[A-Za-z_][A-Za-z0-9_]{0,63}\}$`)

func validExactKey(k EndpointKey) bool {
	if !identifier.MatchString(k.ProjectID) || !methodToken.MatchString(k.Method) || !strings.HasPrefix(k.Path, "/") || len(k.Path) > 16384 || strings.ContainsAny(k.Path, "?#") {
		return false
	}
	u, e := url.Parse(k.Origin)
	if e != nil || u.Path != "" || u.RawQuery != "" || u.ForceQuery || strings.Contains(k.Origin, "#") {
		return false
	}
	origin, e := originOf(u)
	if e != nil || origin != k.Origin {
		return false
	}
	// Check that the exact path is in the same escaped form as BuildObservation.
	p, e := url.Parse(k.Origin + k.Path)
	return e == nil && p.EscapedPath() == k.Path
}

func validTemplate(exact, template string) bool {
	if len(template) > 16384 || !strings.HasPrefix(template, "/") || strings.ContainsAny(template, "?#") {
		return false
	}
	a, b := strings.Split(exact, "/"), strings.Split(template, "/")
	if len(a) != len(b) {
		return false
	}
	found := false
	names := map[string]bool{}
	for i, s := range b {
		if routeParam.MatchString(s) {
			// Explicitly reviewed segments only; do not merge separators or dot segments.
			d, e := url.PathUnescape(a[i])
			if e != nil || d == "" || d == "." || d == ".." || strings.ContainsAny(d, "/\\{}") || names[s] {
				return false
			}
			names[s] = true
			found = true
		} else if a[i] != s || strings.ContainsAny(s, "{}") {
			return false
		}
	}
	return found
}

// Aggregate derives a deterministic inventory from metadata, without touching
// traffic storage. Reject malformed inputs and conflicting evidence IDs rather
// than returning a silently incomplete or cross-scope result. Callers must
// provide a bounded, authorized snapshot with persisted ownership.
func Aggregate(inputs []Input, reviewed []ReviewedRoute) (Inventory, error) {
	rules := make(map[EndpointKey]string, len(reviewed))
	for _, r := range reviewed {
		if !validExactKey(r.Exact) || !validTemplate(r.Exact.Path, r.Template) {
			return Inventory{}, errors.New("invalid reviewed route mapping")
		}
		if old, ok := rules[r.Exact]; ok && old != r.Template {
			return Inventory{}, errors.New("conflicting reviewed route mapping")
		}
		rules[r.Exact] = r.Template
	}
	seen := make(map[string]Observation, len(inputs))
	groups := map[InventoryKey]*Endpoint{}
	out := Inventory{InputCount: len(inputs), Endpoints: []Endpoint{}}
	for _, in := range inputs {
		o, err := BuildObservation(in)
		if err != nil {
			return Inventory{}, err
		}
		if old, ok := seen[o.TrafficID]; ok {
			if !reflect.DeepEqual(old, o) {
				return Inventory{}, errors.New("conflicting traffic metadata for one evidence ID")
			}
			out.DuplicateInputs++
			continue
		}
		seen[o.TrafficID] = o
		key := InventoryKey{EndpointKey: o.Key, Mode: "exact"}
		if tmpl, ok := rules[o.Key]; ok {
			key.Path = tmpl
			key.Mode = "reviewed"
		}
		g := groups[key]
		if g == nil {
			g = &Endpoint{Key: key, FirstSeen: o.Timestamp, LastSeen: o.Timestamp, StatusCounts: map[int]int{}, ClassCounts: map[Class]int{}, QueryNames: []string{}}
			groups[key] = g
		}
		g.Observations = append(g.Observations, o)
		g.Hits++
		g.StatusCounts[o.Status]++
		g.ClassCounts[o.Class]++
		g.APICandidate = g.APICandidate || o.Class == APICandidate
		if o.Timestamp < g.FirstSeen {
			g.FirstSeen = o.Timestamp
		}
		if o.Timestamp > g.LastSeen {
			g.LastSeen = o.Timestamp
		}
	}
	out.UniqueTraffic = len(seen)
	for _, g := range groups {
		names := map[string]bool{}
		for _, o := range g.Observations {
			for _, n := range o.QueryNames {
				names[n] = true
			}
		}
		for n := range names {
			g.QueryNames = append(g.QueryNames, n)
		}
		sort.Strings(g.QueryNames)
		sort.Slice(g.Observations, func(i, j int) bool {
			a, b := g.Observations[i], g.Observations[j]
			if a.Timestamp != b.Timestamp {
				return a.Timestamp < b.Timestamp
			}
			return a.TrafficID < b.TrafficID
		})
		out.Endpoints = append(out.Endpoints, *g)
	}
	sort.Slice(out.Endpoints, func(i, j int) bool {
		a, b := out.Endpoints[i].Key, out.Endpoints[j].Key
		if a.ProjectID != b.ProjectID {
			return a.ProjectID < b.ProjectID
		}
		if a.Origin != b.Origin {
			return a.Origin < b.Origin
		}
		if a.Method != b.Method {
			return a.Method < b.Method
		}
		if a.Path != b.Path {
			return a.Path < b.Path
		}
		return a.Mode < b.Mode
	})
	return out, nil
}
