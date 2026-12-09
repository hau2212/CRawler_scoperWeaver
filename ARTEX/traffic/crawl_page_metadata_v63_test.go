package traffic

import (
	"net/http"
	"net/url"
	"testing"
)

func TestCrawlPageOwnershipMetadataV63(t *testing.T) {
	tr, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	a := crawlOwnership{ProjectID: "p1", TaskID: "13", SessionID: "s1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8081, TargetOrigin: "http://host.docker.internal:5101"}
	b := a
	b.TaskID = "14"
	b.SessionID = "s2"
	b.AccountTag = "admin"
	b.RoleTag = "admin"
	b.ProxyPort = 8082
	seed := func(path string, o *crawlOwnership) {
		t.Helper()
		u, err := url.Parse(a.TargetOrigin + path)
		if err != nil {
			t.Fatal(err)
		}
		tr.recordViews(requestView{method: "GET", url: u, proto: "HTTP/1.1", crawlOwner: o, header: http.Header{"X-Account-Tag": {"untrusted"}}}, responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte("fixture")}, nil)
	}
	seed("/alice", &a)
	seed("/admin", &b)
	seed("/legacy", nil)
	rows, total, err := tr.Page(PageQuery{RespMin: -1, RespMax: -1}, 0, 100)
	if err != nil || total != 3 || len(rows) != 3 {
		t.Fatal("page failed", total, err)
	}
	expected := map[string]crawlOwnership{a.TargetOrigin + "/alice": a, a.TargetOrigin + "/admin": b, a.TargetOrigin + "/legacy": {}}
	for _, r := range rows {
		want, ok := expected[r.URL]
		got := crawlOwnership{ProjectID: r.CrawlProjectID, TaskID: r.CrawlTaskID, SessionID: r.CrawlSessionID, AccountTag: r.CrawlAccountTag, RoleTag: r.CrawlRoleTag, ProxyPort: r.CrawlProxyPort, TargetOrigin: r.CrawlTargetOrigin}
		if !ok || got != want {
			t.Fatalf("wrong metadata for %s: %+v", r.URL, got)
		}
		delete(expected, r.URL)
	}
	if len(expected) != 0 {
		t.Fatal("missing page rows")
	}
	rows, total, err = tr.Page(PageQuery{CrawlTaskID: "13", RespMin: -1, RespMax: -1}, 0, 1)
	if err != nil || total != 1 || len(rows) != 1 || rows[0].CrawlSessionID != "s1" {
		t.Fatal("filtered page metadata failed", total, err)
	}
	t.Log("PASS: authoritative seven-field ownership on Page, legacy has no owner, filtered rows retain metadata")
}
