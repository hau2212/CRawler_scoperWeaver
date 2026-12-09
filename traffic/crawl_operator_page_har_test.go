package traffic

import (
	"encoding/json"
	"net/http"
	"net/url"
	"strings"
	"testing"
)

func TestCrawlOperatorPageHARFiltersV63(t *testing.T) {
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
	seed := func(path string, owner *crawlOwnership) {
		t.Helper()
		u, err := url.Parse(a.TargetOrigin + path)
		if err != nil {
			t.Fatal(err)
		}
		tr.recordViews(requestView{method: "GET", url: u, proto: "HTTP/1.1", crawlOwner: owner}, responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte("fixture " + path)}, nil)
	}
	seed("/alice-one", &a)
	seed("/admin-one", &b)
	seed("/legacy-one", nil)
	seed("/alice-two", &a)
	f := PageQuery{CrawlProjectID: "p1", CrawlTaskID: "13", CrawlSessionID: "s1", CrawlAccountTag: "alice", CrawlRoleTag: "user", CrawlProxyPort: "8081", CrawlTargetOrigin: a.TargetOrigin, CrawlMode: "managed", RespMin: -1, RespMax: -1}
	seen := map[string]bool{}
	for page := 0; page < 2; page++ {
		rows, total, err := tr.Page(f, page, 1)
		if err != nil || total != 2 || len(rows) != 1 || !strings.Contains(rows[0].URL, "/alice-") {
			t.Fatal("page scope failed", rows, total, err)
		}
		seen[rows[0].ID] = true
	}
	if len(seen) != 2 {
		t.Fatal("pagination repeated an exchange")
	}
	doc, meta, err := tr.ExportHAR(f, HARExportOptions{})
	if err != nil || meta.TotalMatched != 2 || meta.Exported != 2 {
		t.Fatal("HAR scope failed", meta, err)
	}
	raw, err := json.Marshal(doc)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(raw), "/alice-one") || !strings.Contains(string(raw), "/alice-two") || strings.Contains(string(raw), "/admin-one") || strings.Contains(string(raw), "/legacy-one") {
		t.Fatal("HAR contains unexpected exchanges")
	}
	check := func(filter PageQuery, want int) {
		t.Helper()
		filter.RespMin = -1
		filter.RespMax = -1
		rows, total, err := tr.Page(filter, 0, 100)
		if err != nil || len(rows) != want || total != want {
			t.Fatal("filter mismatch", filter, total, err)
		}
	}
	check(PageQuery{}, 4)
	check(PageQuery{CrawlMode: "legacy"}, 1)
	check(PageQuery{CrawlMode: "managed"}, 3)
	check(PageQuery{CrawlTaskID: "13", CrawlSessionID: "s2"}, 0)
	check(PageQuery{CrawlAccountTag: "%"}, 0)
	check(PageQuery{CrawlProxyPort: "bad"}, 0)
	check(PageQuery{CrawlMode: "unknown"}, 0)
	check(PageQuery{CrawlMode: "legacy", CrawlTaskID: "13"}, 0)
	t.Log("PASS: exact ownership filters, pagination before LIMIT, scoped HAR, legacy compatibility")
}
