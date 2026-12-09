package traffic

import (
	"net/http"
	"net/url"
	"testing"
	"time"
)

func TestCrawlFactScopeV63(t *testing.T) {
	tr, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	if !tr.fts {
		t.Fatal("FTS required for fact scope test")
	}
	u, err := url.Parse("http://host.docker.internal:5101/profile")
	if err != nil {
		t.Fatal(err)
	}
	a := crawlOwnership{TaskID: "13", ProjectID: "p1", SessionID: "s1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8081, TargetOrigin: "http://host.docker.internal:5101"}
	b := a
	b.TaskID = "14"
	b.SessionID = "s2"
	b.AccountTag = "admin"
	b.RoleTag = "admin"
	b.ProxyPort = 8082
	seed := func(o *crawlOwnership, text string) {
		t.Helper()
		tr.recordViews(requestView{method: "GET", url: u, proto: "HTTP/1.1", crawlOwner: o}, responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte(text)}, nil)
	}
	seed(&a, "alice-only-marker shared-marker")
	for i := 0; i < 10; i++ {
		seed(&b, "admin-only-marker shared-marker")
	}
	seed(nil, "legacy-only-marker shared-marker")
	from, to := time.Now().Unix()-60, time.Now().Unix()+60
	aa, bb := CrawlProofIdentity(a), CrawlProofIdentity(b)
	check := func(o *CrawlProofIdentity, word, task string, expected bool) {
		t.Helper()
		id, ok, err := tr.ResponseContainingForAgent(o, []string{word}, from, to)
		if err != nil || ok != expected {
			t.Fatalf("%s: %s %v %v", word, id, ok, err)
		}
		if !ok {
			return
		}
		var got string
		if err := tr.db.QueryRow(`SELECT COALESCE(crawl_task_id,'') FROM exchanges WHERE id=?`, id).Scan(&got); err != nil || got != task {
			t.Fatalf("wrong owner: %q %v", got, err)
		}
	}
	check(&aa, "shared-marker", "13", true)
	check(&bb, "shared-marker", "14", true)
	check(nil, "shared-marker", "", true)
	check(&aa, "admin-only-marker", "", false)
	check(&bb, "alice-only-marker", "", false)
	check(&aa, "legacy-only-marker", "", false)
	check(nil, "alice-only-marker", "", false)
	bad := aa
	bad.SessionID = ""
	if _, _, err := tr.ResponseContainingForAgent(&bad, []string{"shared-marker"}, from, to); err == nil {
		t.Fatal("invalid scope accepted")
	}
	t.Log("PASS: scoped fact provenance, same target, foreign and legacy denial, filtering before LIMIT")
}
