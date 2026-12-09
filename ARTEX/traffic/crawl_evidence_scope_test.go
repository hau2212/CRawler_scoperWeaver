package traffic

import (
	"context"
	"net/http"
	"net/url"
	"testing"
)

func TestCrawlEvidenceScopeV63(t *testing.T) {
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
	u, err := url.Parse(a.TargetOrigin + "/profile")
	if err != nil {
		t.Fatal(err)
	}
	seed := func(o *crawlOwnership, marker string) string {
		t.Helper()
		tr.recordViews(requestView{method: "GET", url: u, proto: "HTTP/1.1", crawlOwner: o}, responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte(marker)}, nil)
		var id string
		if err := tr.db.QueryRow(`SELECT id FROM exchanges ORDER BY rowid DESC LIMIT 1`).Scan(&id); err != nil {
			t.Fatal(err)
		}
		return id
	}
	own, foreign, legacy := seed(&a, "alice"), seed(&b, "admin"), seed(nil, "legacy")
	aa := CrawlProofIdentity(a)
	ctx, err := WithCrawlEvidenceScope(context.Background(), &aa)
	if err != nil {
		t.Fatal(err)
	}
	standard, err := WithCrawlEvidenceScope(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	check := func(c context.Context, ids []string, want bool) {
		t.Helper()
		calls := 0
		err := tr.ReadEvidence(c, ids, func(e EvidenceExchange) error { calls++; return nil })
		if want {
			if err != nil || calls != len(ids) {
				t.Fatal("allowed read failed", err, calls)
			}
		} else if err == nil || calls != 0 {
			t.Fatal("partial or foreign evidence copied", err, calls)
		}
	}
	check(ctx, []string{own}, true)
	check(ctx, []string{own, foreign}, false)
	check(ctx, []string{legacy}, false)
	check(ctx, []string{"missing"}, false)
	check(standard, []string{legacy}, true)
	check(standard, []string{own}, false)
	check(context.Background(), []string{own, foreign, legacy}, true)
	if err := tr.CheckCrawlEvidence(context.Background(), []string{own}); err == nil {
		t.Fatal("unscoped preflight allowed")
	}
	if err := tr.CheckCrawlEvidence(ctx, []string{own, foreign}); err == nil {
		t.Fatal("foreign preflight allowed")
	}
	if ok, err := tr.ExchangeExists(ctx, foreign); ok || err == nil {
		t.Fatal("foreign existence disclosed")
	}
	if ok, err := tr.ExchangeExists(ctx, own); !ok || err != nil {
		t.Fatal("own exchange unavailable", err)
	}
	aa.SessionID = ""
	if _, err := WithCrawlEvidenceScope(context.Background(), &aa); err == nil {
		t.Fatal("invalid identity accepted")
	}
	t.Log("PASS: same-target evidence isolation, whole-batch denial, standard/managed separation, unscoped preflight denial")
}
