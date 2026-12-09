package traffic

import (
	"errors"
	"net/http"
	"net/url"
	"testing"
)

func TestCrawlBulkDeleteGuardV63(t *testing.T) {
	tr, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	a := crawlOwnership{TaskID: "13", SessionID: "s1", ProjectID: "p1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8081, TargetOrigin: "http://host.docker.internal:5101"}
	b := a
	b.TaskID = "14"
	b.SessionID = "s2"
	b.AccountTag = "admin"
	b.RoleTag = "admin"
	b.ProxyPort = 8082
	seed := func(origin string, o *crawlOwnership) {
		t.Helper()
		u, err := url.Parse(origin + "/profile")
		if err != nil {
			t.Fatal(err)
		}
		tr.recordViews(requestView{method: "GET", url: u, proto: "HTTP/1.1", crawlOwner: o}, responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte("test-body")}, nil)
	}
	seed(a.TargetOrigin, &a)
	seed(b.TargetOrigin, &b)
	seed(a.TargetOrigin, nil)
	seed("http://legacy.example", nil)
	check := func(total, managed int) {
		t.Helper()
		var n, m, bodies int
		if err := tr.db.QueryRow(`SELECT COUNT(*),COUNT(crawl_task_id) FROM exchanges`).Scan(&n, &m); err != nil {
			t.Fatal(err)
		}
		if err := tr.db.QueryRow(`SELECT COUNT(*) FROM exchange_bodies`).Scan(&bodies); err != nil {
			t.Fatal(err)
		}
		if n != total || m != managed || bodies != total {
			t.Fatalf("counts: exchanges=%d managed=%d bodies=%d", n, m, bodies)
		}
	}
	check(4, 2)
	// Host matching is a substring LIKE predicate in the legacy implementation.
	for _, host := range []string{"host.docker.internal", "docker", "%", "", "_"} {
		if n, err := tr.DeleteHost(host); n != 0 || !errors.Is(err, errCrawlUnscopedDelete) {
			t.Fatalf("unsafe host deletion %q: %d %v", host, n, err)
		}
		check(4, 2)
	}
	if n, bytes, err := tr.DeleteAll(); n != 0 || bytes != 0 || !errors.Is(err, errCrawlUnscopedDelete) {
		t.Fatal("unsafe global deletion", n, bytes, err)
	}
	check(4, 2)
	if n, err := tr.DeleteHost("legacy.example"); n != 1 || err != nil {
		t.Fatal("legacy deletion failed", n, err)
	}
	check(3, 2)
	// A separate legacy-only store still supports global cleanup.
	legacy, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer legacy.Close()
	u, err := url.Parse("http://legacy.example/profile")
	if err != nil {
		t.Fatal(err)
	}
	legacy.recordViews(requestView{method: "GET", url: u, proto: "HTTP/1.1"}, responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte("legacy")}, nil)
	if n, _, err := legacy.DeleteAll(); n != 1 || err != nil {
		t.Fatal("legacy global deletion failed", n, err)
	}
	if n, err := legacy.Count(); n != 0 || err != nil {
		t.Fatal("legacy rows remain", n, err)
	}
	t.Log("PASS: managed bulk deletion denied; mixed-host rows and bodies preserved; legacy deletion works")
}
