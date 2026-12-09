package traffic

import (
	"context"
	"database/sql"
	"path/filepath"
	"testing"
)

func TestCrawlOwnershipSchemaV63(t *testing.T) {
	ctx := context.Background()
	store, err := sql.Open("sqlite", filepath.Join(t.TempDir(), "index.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	conn, err := store.Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := conn.ExecContext(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	count := func(q string, args ...any) int {
		t.Helper()
		var n int
		if err := conn.QueryRowContext(ctx, q, args...).Scan(&n); err != nil {
			t.Fatal(err)
		}
		return n
	}
	exec(indexSchema)
	exec(`INSERT INTO exchanges(id,ts,host,url) VALUES('legacy',1,'lab','http://lab/')`)
	exec(`INSERT INTO exchange_bodies(id,req_head,resp_head) VALUES('legacy','original request','original response')`)
	for i := 0; i < 2; i++ {
		if err := ensureCrawlOwnershipSchema(ctx, conn); err != nil {
			t.Fatal(err)
		}
	}
	if count(`SELECT count(*) FROM exchanges WHERE id='legacy' AND crawl_session_id IS NULL`) != 1 {
		t.Fatal("legacy ownership changed")
	}
	if count(`SELECT count(*) FROM exchange_bodies WHERE id='legacy' AND req_head='original request' AND resp_head='original response'`) != 1 {
		t.Fatal("legacy bodies changed")
	}
	if count(`SELECT count(*) FROM sqlite_master WHERE type='index' AND name IN ('idx_ex_crawl_session_ts','idx_ex_crawl_task_session','idx_ex_crawl_project_ts')`) != 3 {
		t.Fatal("missing indexes")
	}
	exec(`INSERT INTO exchanges(id,ts,host) VALUES('standard',2,'lab')`)
	if _, err := conn.ExecContext(ctx, `INSERT INTO exchanges(id,crawl_session_id) VALUES('partial','s1')`); err == nil {
		t.Fatal("partial ownership accepted")
	}
	if _, err := conn.ExecContext(ctx, `UPDATE exchanges SET crawl_task_id='13' WHERE id='legacy'`); err == nil {
		t.Fatal("partial update accepted")
	}
	const insert = `INSERT INTO exchanges(id,ts,host,crawl_project_id,crawl_task_id,crawl_session_id,crawl_account_tag,crawl_role_tag,crawl_proxy_port,crawl_target_origin) VALUES(?,?,?,?,?,?,?,?,?,?)`
	exec(insert, "a", 3, "lab", "p1", "13", "s1", "alice", "user", 8093, "http://lab:5101")
	exec(insert, "b", 4, "lab", "p1", "14", "s2", "admin", "admin", 8094, "http://lab:5101")
	if count(`SELECT count(*) FROM exchanges WHERE crawl_task_id=? AND crawl_session_id=?`, "13", "s1") != 1 {
		t.Fatal("scope query returned wrong count")
	}
	if count(`SELECT count(*) FROM exchanges WHERE crawl_task_id=? AND crawl_session_id=? AND id='b'`, "13", "s1") != 0 {
		t.Fatal("cross-session query returned row")
	}
	if _, err := conn.ExecContext(ctx, insert, "bad", 5, "lab", "p1", "13", "s1", "alice", "user", 0, "http://lab:5101"); err == nil {
		t.Fatal("invalid port accepted")
	}
	// Old capture paths still omit the new columns; they must remain unowned.
	exec(`INSERT OR REPLACE INTO exchanges(id,ts,host) VALUES('a',6,'lab')`)
	if count(`SELECT count(*) FROM exchanges WHERE id='a' AND crawl_session_id IS NULL`) != 1 {
		t.Fatal("replacement inherited previous ownership")
	}
	t.Log("PASS: repeatable migration, legacy preservation, complete ownership shape and scoped SQL")
}
