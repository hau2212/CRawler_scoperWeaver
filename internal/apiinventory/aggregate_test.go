package apiinventory

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

func TestAggregateV642Exact(t *testing.T) {
	a := fixture()
	b := a
	b.TrafficID = "exchange-2"
	b.Timestamp = 2
	b.URL = a.Owner.TargetOrigin + "/api/products?sort=name&token=secret-fixture"
	b.Owner.AccountTag = "alice"
	b.Owner.RoleTag = "user"
	b.Owner.SessionID = "session-user"
	b.Owner.TaskID = "2"
	b.Owner.ProxyPort = 8082
	b.Status = 403
	b.ContentType = "text/html"
	c := a
	c.TrafficID = "exchange-3"
	c.Method = "POST"
	d := a
	d.TrafficID = "exchange-4"
	d.Owner.ProjectID = "other"
	e := a
	e.TrafficID = "exchange-5"
	e.Owner.TargetOrigin = "http://host.docker.internal:5000"
	e.URL = e.Owner.TargetOrigin + "/api/products"
	f := a
	f.TrafficID = "exchange-6"
	f.URL = a.Owner.TargetOrigin + "/api/products/"
	g := a
	g.TrafficID = "exchange-7"
	g.URL = a.Owner.TargetOrigin + "/logo.png"
	g.ContentType = "image/png"
	h := a
	h.TrafficID = "exchange-8"
	h.URL = a.Owner.TargetOrigin + "/api/products/101"
	j := h
	j.TrafficID = "exchange-9"
	j.URL = a.Owner.TargetOrigin + "/api/products/102"
	in := []Input{a, b, c, d, e, f, g, h, j, a}
	got, err := Aggregate(in, nil)
	if err != nil {
		t.Fatal(err)
	}
	if got.InputCount != 10 || got.UniqueTraffic != 9 || got.DuplicateInputs != 1 || len(got.Endpoints) != 8 {
		t.Fatalf("counts %+v", got)
	}
	found := false
	for _, ep := range got.Endpoints {
		if ep.Hits == 2 {
			found = true
			if ep.StatusCounts[403] != 1 || ep.StatusCounts[200] != 1 || ep.FirstSeen != 1 || ep.LastSeen != 2 || ep.Observations[0].Owner != a.Owner || ep.Observations[1].Owner != b.Owner || !reflect.DeepEqual(ep.QueryNames, []string{"page", "sort", "token"}) {
				t.Fatal(ep)
			}
		}
		if ep.Key.Path == "/logo.png" && ep.APICandidate {
			t.Fatal("static candidate")
		}
	}
	if !found {
		t.Fatal("group missing")
	}
	raw, _ := json.Marshal(got)
	if strings.Contains(string(raw), "secret-fixture") {
		t.Fatal("query value leaked")
	}
	for i, k := 0, len(in)-1; i < k; i, k = i+1, k-1 {
		in[i], in[k] = in[k], in[i]
	}
	again, err := Aggregate(in, nil)
	if err != nil || !reflect.DeepEqual(got, again) {
		t.Fatal("nondeterministic output", err)
	}
}

func TestAggregateV642Reviewed(t *testing.T) {
	a := fixture()
	a.URL = a.Owner.TargetOrigin + "/api/products/101"
	b := a
	b.TrafficID = "exchange-2"
	b.URL = a.Owner.TargetOrigin + "/api/products/102"
	c := a
	c.TrafficID = "exchange-3"
	c.URL = a.Owner.TargetOrigin + "/api/products/103"
	d := a
	d.TrafficID = "exchange-4"
	d.Owner.ProjectID = "other"
	e := a
	e.TrafficID = "exchange-5"
	e.Method = "POST"
	oa, _ := BuildObservation(a)
	ob, _ := BuildObservation(b)
	rules := []ReviewedRoute{{oa.Key, "/api/products/{id}"}, {ob.Key, "/api/products/{id}"}}
	got, err := Aggregate([]Input{a, b, c, d, e}, rules)
	if err != nil || len(got.Endpoints) != 4 {
		t.Fatal(got, err)
	}
	n := 0
	for _, ep := range got.Endpoints {
		if ep.Key.Mode == "reviewed" {
			n++
			if ep.Hits != 2 || ep.Key.Path != "/api/products/{id}" || ep.Observations[0].Key.Path == ep.Observations[1].Key.Path {
				t.Fatal(ep)
			}
		}
	}
	if n != 1 {
		t.Fatal(n)
	}
	for _, bad := range []string{"/api/other/{id}", "/api/products/*", "/api/products/{id}/", "/api/products/101"} {
		if _, err := Aggregate([]Input{a}, []ReviewedRoute{{oa.Key, bad}}); err == nil {
			t.Fatal("accepted bad mapping", bad)
		}
	}
	if _, err := Aggregate([]Input{a}, append(rules, ReviewedRoute{oa.Key, "/api/products/{product}"})); err == nil {
		t.Fatal("conflicting mapping accepted")
	}
}

func TestAggregateV642RejectConflicts(t *testing.T) {
	a := fixture()
	b := a
	b.Owner.AccountTag = "other"
	if _, err := Aggregate([]Input{a, b}, nil); err == nil {
		t.Fatal("conflicting ownership accepted")
	}
	b = a
	b.Owner = Ownership{}
	if _, err := Aggregate([]Input{a, b}, nil); err == nil {
		t.Fatal("unowned accepted")
	}
	b = a
	b.Status = 500
	if _, err := Aggregate([]Input{a, b}, nil); err == nil {
		t.Fatal("conflicting status accepted")
	}
	got, err := Aggregate(nil, nil)
	if err != nil || got.Endpoints == nil || got.UniqueTraffic != 0 {
		t.Fatal(got, err)
	}
}
