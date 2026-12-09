package traffic

import (
	"strings"
	"testing"
)

func TestCrawlScopedTrafficV63(t *testing.T) {
	tr, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	a := crawlOwnership{ProjectID: "p1", TaskID: "13", SessionID: "s1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8093, TargetOrigin: "http://host.docker.internal:5101"}
	b := a
	b.TaskID = "14"
	b.SessionID = "s2"
	b.AccountTag = "admin"
	b.RoleTag = "admin"
	b.ProxyPort = 8094
	other := a
	other.ProjectID = "p2"
	old := a
	old.SessionID = "old"
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := tr.db.Exec(q, args...); err != nil {
			t.Fatal(err)
		}
	}
	seed := func(id string, ts int, o *crawlOwnership) {
		t.Helper()
		exec(`INSERT INTO exchanges(id,ts,host,method,url_template,url,status,content_type,req_len,resp_len,path) VALUES(?,?,'host.docker.internal','GET','/profile','http://host.docker.internal:5101/profile',200,'text/plain',0,1,'')`, id, ts)
		if o != nil {
			exec(`UPDATE exchanges SET crawl_task_id=?,crawl_session_id=?,crawl_project_id=?,crawl_account_tag=?,crawl_role_tag=?,crawl_proxy_port=?,crawl_target_origin=? WHERE id=?`, append(o.readArgs(), id)...)
		}
	}
	seed("a1", 1, &a)
	seed("a2", 2, &a)
	seed("b", 3, &b)
	seed("other", 4, &other)
	seed("old", 5, &old)
	seed("legacy", 6, nil)
	rows, err := tr.queryScoped(&a, "host.docker.internal:5101", "profile", "", 0, 1)
	if err != nil || len(rows) != 1 || rows[0].ID != "a2" {
		t.Fatalf("scope before pagination: %v %v", rows, err)
	}
	rows, err = tr.queryScoped(&a, "host.docker.internal:5101", "profile", "", 1, 1)
	if err != nil || len(rows) != 1 || rows[0].ID != "a1" {
		t.Fatalf("second scoped page: %v %v", rows, err)
	}
	rows, err = tr.queryScoped(&a, "host.docker.internal:5101", "profile", "", 2, 1)
	if err != nil || len(rows) != 0 {
		t.Fatalf("scope page leak: %v %v", rows, err)
	}
	rows, err = tr.queryScoped(&b, "host.docker.internal", "", "", 0, 10)
	if err != nil || len(rows) != 1 || rows[0].ID != "b" {
		t.Fatalf("admin scope: %v %v", rows, err)
	}
	if err := tr.checkCrawlRead(&a, "a1", false); err != nil {
		t.Fatal(err)
	}
	for _, id := range []string{"b", "other", "old", "legacy", "absent"} {
		if tr.checkCrawlRead(&a, id, false) != errCrawlReadDenied {
			t.Fatal("foreign exchange permitted", id)
		}
	}
	own, foreign, shared := strings.Repeat("a", 64), strings.Repeat("b", 64), strings.Repeat("c", 64)
	for _, ref := range [][2]string{{own, "a1"}, {foreign, "b"}, {shared, "a1"}, {shared, "b"}} {
		exec(`INSERT INTO blob_refs(hash,exchange_id) VALUES(?,?)`, ref[0], ref[1])
	}
	for _, h := range []string{own, shared} {
		if err := tr.checkCrawlRead(&a, h, true); err != nil {
			t.Fatal(err)
		}
	}
	for _, h := range []string{foreign, strings.Repeat("d", 64), "bad"} {
		if tr.checkCrawlRead(&a, h, true) != errCrawlReadDenied {
			t.Fatal("foreign blob permitted")
		}
	}
	tools, err := tr.ToolsForCrawl(CrawlProofIdentity(a))
	if err != nil || len(tools) != 4 {
		t.Fatal("scoped tools missing", err)
	}
	a.SessionID = ""
	if tools, err := tr.ToolsForCrawl(CrawlProofIdentity(a)); err == nil || len(tools) != 0 {
		t.Fatal("invalid scope accepted")
	}
	t.Log("PASS: scoped pagination, exact identity, direct ID/blob denial, invalid scope rejected")
}
