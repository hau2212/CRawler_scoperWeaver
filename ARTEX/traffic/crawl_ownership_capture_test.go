package traffic

import (
	"net/http"
	"net/url"
	"testing"
)

func TestCrawlOwnershipCaptureV63(t *testing.T) {
	tr, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	u, err := url.Parse("http://host.docker.internal:5101/api/test")
	if err != nil {
		t.Fatal(err)
	}
	a := crawlOwnership{ProjectID: "p1", TaskID: "13", SessionID: "s1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8093, TargetOrigin: "http://host.docker.internal:5101"}
	b := crawlOwnership{ProjectID: "p1", TaskID: "14", SessionID: "s2", AccountTag: "admin", RoleTag: "admin", ProxyPort: 8094, TargetOrigin: "http://host.docker.internal:5101"}
	rq := requestView{method: "GET", url: u, proto: "HTTP/1.1", header: http.Header{"X-Account-Tag": {"alice"}, "X-Role-Tag": {"user"}}}
	rs := responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte("local evidence")}
	count := func(q string, args ...any) int {
		t.Helper()
		var n int
		if err := tr.db.QueryRow(q, args...).Scan(&n); err != nil {
			t.Fatal(err)
		}
		return n
	}
	rq.crawlOwner = &a
	tr.recordViews(rq, rs, nil)
	rq.crawlOwner = &b
	tr.recordViews(rq, rs, nil)
	rq.crawlOwner = nil
	// Identical account headers alone never create ownership.
	tr.recordViews(rq, rs, nil)
	if err := tr.RecordExternal(ExternalExchange{Method: "GET", URL: u.String(), Status: 200, ResponseBody: "external"}); err != nil {
		t.Fatal(err)
	}
	rq.crawlOwner = &a
	sid, err := tr.recordStreamStart(rq, rs, "sse", nil)
	if err != nil {
		t.Fatal(err)
	}
	if count(`SELECT count(*) FROM exchanges WHERE crawl_task_id='13' AND crawl_session_id='s1' AND crawl_project_id='p1' AND crawl_account_tag='alice' AND crawl_role_tag='user' AND crawl_proxy_port=8093 AND crawl_target_origin='http://host.docker.internal:5101'`) != 2 {
		t.Fatal("alice metadata incorrect")
	}
	if count(`SELECT count(*) FROM exchanges WHERE crawl_task_id='14' AND crawl_session_id='s2'`) != 1 {
		t.Fatal("admin metadata incorrect")
	}
	if count(`SELECT count(*) FROM exchanges WHERE crawl_session_id IS NULL`) != 2 {
		t.Fatal("untrusted capture acquired ownership")
	}
	if count(`SELECT count(*) FROM exchanges WHERE id=? AND crawl_session_id='s1'`, sid) != 1 {
		t.Fatal("stream ownership missing")
	}
	if count(`SELECT count(*) FROM exchanges e JOIN exchange_bodies b ON e.id=b.id`) != 5 {
		t.Fatal("missing bodies")
	}
	wrong := a
	wrong.TargetOrigin = "http://host.docker.internal:5102"
	rq.crawlOwner = &wrong
	tr.recordViews(rq, rs, nil)
	if _, err := tr.recordStreamStart(rq, rs, "sse", nil); err == nil {
		t.Fatal("out-of-origin stream accepted")
	}
	bad := a
	bad.SessionID = ""
	rq.crawlOwner = &bad
	tr.recordViews(rq, rs, nil)
	if count(`SELECT count(*) FROM exchanges`) != 5 {
		t.Fatal("invalid identity was stored")
	}
	// Force the owner write to fail inside a real capture transaction.
	if _, err := tr.db.Exec(`CREATE TRIGGER test_owner_reject BEFORE UPDATE OF crawl_session_id ON exchanges WHEN NEW.crawl_session_id='s1' BEGIN SELECT RAISE(ABORT,'test rollback'); END;`); err != nil {
		t.Fatal(err)
	}
	rq.crawlOwner = &a
	tr.recordViews(rq, rs, nil)
	if _, err := tr.recordStreamStart(rq, rs, "sse", nil); err == nil {
		t.Fatal("stream ignored failed ownership")
	}
	if count(`SELECT count(*) FROM exchanges`) != 5 || count(`SELECT count(*) FROM exchange_bodies`) != 5 {
		t.Fatal("partial capture survived ownership failure")
	}
	t.Log("PASS: HTTP/stream ownership atomic, external and header-only unowned, origin check, rollback")
}
