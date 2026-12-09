package apiinventory

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func correlationFixture(t *testing.T) (CorrelationInput, Input) {
	t.Helper()
	root, s, o := observationFixtureV644B(t)
	rec, e := SaveUIBrowserObservation(root, s, obsJSONV644B(t, o))
	if e != nil {
		t.Fatal(e)
	}
	raw, e := os.ReadFile(filepath.Join(root, s.Owner.TaskID, o.ActionID+".json"))
	if e != nil {
		t.Fatal(e)
	}
	var a UIActionDeclaration
	if e = json.Unmarshal(raw, &a); e != nil {
		t.Fatal(e)
	}
	return CorrelationInput{a, rec}, Input{TrafficID: "e1", Timestamp: *o.StartedAtMS / 1000, URL: s.Owner.TargetOrigin + o.Requests[0].Path + "?page=2", Method: "GET", Status: 200, ContentType: "application/json", Owner: s.Owner}
}
func TestCorrelationV645AUnique(t *testing.T) {
	p, in := correlationFixture(t)
	other := in
	other.TrafficID = "e2"
	other.Owner.AccountTag = "bob"
	got, e := CorrelateUIRequests([]CorrelationInput{p}, []Input{in, other})
	if e != nil || len(got) != 1 || got[0].Status != "candidate" || got[0].CandidateTrafficID != "e1" {
		t.Fatal(got, e)
	}
}
func TestCorrelationV645AAmbiguous(t *testing.T) {
	p, in := correlationFixture(t)
	other := in
	other.TrafficID = "e2"
	other.URL = strings.Replace(in.URL, "page=2", "page=3", 1)
	other.Status = 403
	got, e := CorrelateUIRequests([]CorrelationInput{p}, []Input{in, other})
	if e != nil || len(got) != 1 || got[0].Status != "ambiguous" || got[0].CandidateTrafficID != "" {
		t.Fatal(got, e)
	}
	q := p
	q.Declaration.ActionID = strings.Repeat("a", 32)
	q.Record.Observation.ActionID = q.Declaration.ActionID
	q.Declaration.Scope.IntentID++
	q.Declaration.Scope.BrowserSession += "-other"
	q.Record.Scope = q.Declaration.Scope
	q.Record.Observation.BrowserSession = q.Declaration.Scope.BrowserSession
	got, e = CorrelateUIRequests([]CorrelationInput{p, q}, []Input{in})
	if e != nil || len(got) != 2 || got[0].Status != "ambiguous" || got[1].Status != "ambiguous" {
		t.Fatal(got, e)
	}
}
func TestCorrelationV645AReject(t *testing.T) {
	p, in := correlationFixture(t)
	for _, change := range []func(*CorrelationInput, *Input){
		func(p *CorrelationInput, i *Input) { i.Owner.TaskID = "2" },
		func(p *CorrelationInput, i *Input) { i.Owner.SessionID = "s2" },
		func(p *CorrelationInput, i *Input) { i.Owner.ProjectID = "p2" },
		func(p *CorrelationInput, i *Input) { i.Owner.RoleTag = "admin" },
		func(p *CorrelationInput, i *Input) { i.Owner.ProxyPort++ },
		func(p *CorrelationInput, i *Input) {
			i.Owner.TargetOrigin = "http://host.docker.internal:5102"
			i.URL = strings.Replace(i.URL, ":5101", ":5102", 1)
		},
		func(p *CorrelationInput, i *Input) { i.Method = "POST" },
		func(p *CorrelationInput, i *Input) { i.URL = i.Owner.TargetOrigin + "/api/products/102" },
		func(p *CorrelationInput, i *Input) { i.Timestamp += 100 },
		func(p *CorrelationInput, i *Input) { i.Status = 403 },
		func(p *CorrelationInput, i *Input) { i.Rewritten = true },
		func(p *CorrelationInput, i *Input) { p.Record.Observation.DroppedRequests = 1 },
		func(p *CorrelationInput, i *Input) { p.Record.Observation.ActionStatus = "failed" },
		func(p *CorrelationInput, i *Input) { p.Record.Observation.Requests[0].Phase = "settle" },
		func(p *CorrelationInput, i *Input) { p.Record.Observation.Requests[0].Failed = true },
	} {
		q, j := p, in
		q.Record.Observation.Requests = append([]UIObservedRequest(nil), p.Record.Observation.Requests...)
		change(&q, &j)
		got, e := CorrelateUIRequests([]CorrelationInput{q}, []Input{j})
		if e != nil || len(got) != 1 || got[0].Status != "unknown" || got[0].CandidateTrafficID != "" {
			t.Fatal(got, e)
		}
	}
	if _, e := CorrelateUIRequests([]CorrelationInput{p}, []Input{in, in}); e == nil {
		t.Fatal("duplicate traffic accepted")
	}
	if _, e := CorrelateUIRequests([]CorrelationInput{p, p}, []Input{in}); e == nil {
		t.Fatal("duplicate action accepted")
	}
	p.Record.Scope.IntentID++
	if _, e := CorrelateUIRequests([]CorrelationInput{p}, []Input{in}); e == nil {
		t.Fatal("scope mismatch accepted")
	}
}

func TestCorrelationV645ARepeatAndMissing(t *testing.T) {
	p, in := correlationFixture(t)
	r := p.Record.Observation.Requests[0]
	r.Sequence = 2
	p.Record.Observation.Requests = append(p.Record.Observation.Requests, r)
	got, e := CorrelateUIRequests([]CorrelationInput{p}, []Input{in})
	if e != nil || len(got) != 2 || got[0].Status != "ambiguous" || got[1].Status != "ambiguous" {
		t.Fatal(got, e)
	}
	got, e = CorrelateUIRequests([]CorrelationInput{p}, nil)
	if e != nil || len(got) != 2 || got[0].Status != "unknown" || got[1].Status != "unknown" {
		t.Fatal(got, e)
	}
}
