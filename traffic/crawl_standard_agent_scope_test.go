package traffic

import (
	"strings"
	"testing"
)

func TestCrawlStandardAgentScopeV63(t *testing.T) {
	tr, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := tr.db.Exec(q, args...); err != nil {
			t.Fatal(err)
		}
	}
	for _, id := range []string{"legacy", "managed"} {
		exec(`INSERT INTO exchanges(id,ts,host,method,url_template,url,status,content_type,req_len,resp_len,path) VALUES(?,1,'host.docker.internal','GET','/profile','http://host.docker.internal:5101/profile',200,'text/plain',0,1,'')`, id)
	}
	o := crawlOwnership{TaskID: "1", SessionID: "s1", ProjectID: "p1", AccountTag: "alice", RoleTag: "user", ProxyPort: 8081, TargetOrigin: "http://host.docker.internal:5101"}
	exec(`UPDATE exchanges SET crawl_task_id=?,crawl_session_id=?,crawl_project_id=?,crawl_account_tag=?,crawl_role_tag=?,crawl_proxy_port=?,crawl_target_origin=? WHERE id='managed'`, o.readArgs()...)
	legacy := &crawlOwnership{}
	rows, err := tr.queryScoped(legacy, "host.docker.internal:5101", "", "", 0, 10)
	if err != nil || len(rows) != 1 || rows[0].ID != "legacy" {
		t.Fatal("standard scope leak", rows, err)
	}
	if tr.checkCrawlRead(legacy, "managed", false) != errCrawlReadDenied || tr.checkCrawlRead(legacy, "legacy", false) != nil {
		t.Fatal("direct ID policy failed")
	}
	h := strings.Repeat("a", 64)
	exec(`INSERT INTO blob_refs(hash,exchange_id) VALUES(?,'managed')`, h)
	if tr.checkCrawlRead(legacy, h, true) != errCrawlReadDenied {
		t.Fatal("managed blob leaked")
	}
	if len(tr.ToolsForAgent(nil)) != 4 {
		t.Fatal("missing tools")
	}
	t.Log("PASS: standard agents see legacy only; managed IDs and blobs denied")
}
