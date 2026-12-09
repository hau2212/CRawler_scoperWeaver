package apiinventory

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

func fixture() Input {
	return Input{TrafficID: "exchange-1", Timestamp: 1, URL: "http://host.docker.internal:5101/api/products?page=1", Method: "GET", Status: 200, ContentType: "application/json; charset=utf-8", Owner: Ownership{ProjectID: "lab", TaskID: "1", SessionID: "session-admin", AccountTag: "admin", RoleTag: "admin", ProxyPort: 8081, TargetOrigin: "http://host.docker.internal:5101"}}
}

func TestClassificationV641(t *testing.T) {
	for _, c := range []struct {
		path, media string
		status      int
		want        Class
	}{
		{"/products", "application/json; charset=UTF-8", 200, APICandidate},
		{"/api/products", "text/html", 403, APICandidate},
		{"/graphql", "", 500, APICandidate},
		{"/home", "text/html", 200, Document},
		{"/home", "application/xhtml+xml", 200, Document},
		{"/api/logo", "image/png", 200, StaticResource},
		{"/styles.css", "text/css", 200, StaticResource},
		{"/events", "text/event-stream", 200, Stream},
		{"/socket", "", 101, Stream},
		{"/download", "application/octet-stream", 200, Unknown},
		{"/operation", "", 204, Unknown},
		{"/operation", "application/problem+json", 404, APICandidate},
	} {
		t.Run(c.path+c.media, func(t *testing.T) {
			in := fixture()
			in.URL = in.Owner.TargetOrigin + c.path
			in.ContentType = c.media
			in.Status = c.status
			got, err := BuildObservation(in)
			if err != nil || got.Class != c.want {
				t.Fatalf("class=%v want=%v err=%v", got.Class, c.want, err)
			}
			if got.TriggerStatus != "unknown" || got.Status != c.status {
				t.Fatal("invented trigger or lost status")
			}
		})
	}
}

func TestExactIdentityV641(t *testing.T) {
	base := fixture()
	a, err := BuildObservation(base)
	if err != nil {
		t.Fatal(err)
	}
	b := base
	b.URL = base.Owner.TargetOrigin + "/api/products?sort=name&page=2&token=secret-fixture"
	b.Owner.AccountTag = "alice"
	b.Owner.RoleTag = "user"
	b.Owner.SessionID = "session-user"
	b.Owner.TaskID = "2"
	b.Owner.ProxyPort = 8082
	b.TrafficID = "exchange-2"
	obs, err := BuildObservation(b)
	if err != nil {
		t.Fatal(err)
	}
	if obs.Key != a.Key || obs.Owner == a.Owner || obs.TrafficID == a.TrafficID {
		t.Fatal("key or evidence identity mismatch")
	}
	if !reflect.DeepEqual(obs.QueryNames, []string{"page", "sort", "token"}) {
		t.Fatal(obs.QueryNames)
	}
	encoded, _ := json.Marshal(obs)
	if strings.Contains(string(encoded), "secret-fixture") {
		t.Fatal("query value leaked")
	}
	for _, change := range []func(*Input){
		func(x *Input) { x.Method = "POST" }, func(x *Input) { x.Method = "get" }, func(x *Input) { x.Owner.ProjectID = "other" },
		func(x *Input) {
			x.Owner.TargetOrigin = "http://host.docker.internal:5000"
			x.URL = x.Owner.TargetOrigin + "/api/products"
		},
		func(x *Input) { x.URL = x.Owner.TargetOrigin + "/api/products/" }, func(x *Input) { x.URL = x.Owner.TargetOrigin + "/api/Products" },
		func(x *Input) { x.URL = x.Owner.TargetOrigin + "/api/products/101" }, func(x *Input) { x.URL = x.Owner.TargetOrigin + "/api%2Fproducts" },
	} {
		x := base
		change(&x)
		o, e := BuildObservation(x)
		if e != nil || o.Key == a.Key {
			t.Fatalf("incorrect merge: %+v err=%v", o.Key, e)
		}
	}
	for _, p := range []string{"/api/products/101", "/api/products/102", "/api/v1/products", "/api/v2/products", "/a/../api/products"} {
		x := base
		x.URL = x.Owner.TargetOrigin + p
		o, e := BuildObservation(x)
		if e != nil || o.Key.Path != p {
			t.Fatalf("path altered: %v %v", o.Key.Path, e)
		}
	}
}

func TestRejectUnownedOrMismatchedV641(t *testing.T) {
	for _, change := range []func(*Input){
		func(x *Input) { x.Owner = Ownership{} }, func(x *Input) { x.Owner.RoleTag = "" }, func(x *Input) { x.Owner.ProxyPort = 80 }, func(x *Input) { x.Owner.TaskID = "0" },
		func(x *Input) { x.URL = "http://host.docker.internal:5000/api/products" }, func(x *Input) { x.URL = "https://host.docker.internal:5101/api/products" },
		func(x *Input) { x.URL = "http://user:pass@host.docker.internal:5101/api/products" }, func(x *Input) { x.URL = "http://host.docker.internal:5101.evil/api" },
		func(x *Input) { x.URL = x.Owner.TargetOrigin + "/api?x=%ZZ" }, func(x *Input) { x.Owner.TargetOrigin += "/api" }, func(x *Input) { x.Owner.TargetOrigin += "?" },
		func(x *Input) { x.TrafficID = "" }, func(x *Input) { x.Method = "GET\n" }, func(x *Input) { x.Status = 999 },
	} {
		x := fixture()
		change(&x)
		if _, err := BuildObservation(x); err == nil {
			t.Fatal("accepted invalid input")
		}
	}
}
