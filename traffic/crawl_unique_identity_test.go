package traffic

import (
	"net/http"
	"net/url"
	"regexp"
	"sync"
	"testing"
	"time"
)

func TestCrawlUniqueTrafficIDV63(t *testing.T) {
	now := time.Unix(1796510000, 0)
	ids := make(chan string, 12000)
	var wg sync.WaitGroup
	for i := 0; i < 4; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			// Independent recorder instances simulate fresh process counters.
			tr := &Traffic{}
			for j := 0; j < 3000; j++ {
				id, err := tr.newExchangeID(now)
				if err != nil {
					t.Error(err)
					return
				}
				ids <- id
			}
		}()
	}
	wg.Wait()
	close(ids)
	seen := map[string]bool{}
	valid := regexp.MustCompile(`^1796510000-[0-9a-f]{32}$`)
	for id := range ids {
		if !valid.MatchString(id) || seen[id] {
			t.Fatalf("invalid or duplicate id: %s", id)
		}
		seen[id] = true
	}
	if len(seen) != 12000 {
		t.Fatalf("generated %d IDs", len(seen))
	}
}

func TestCrawlTrafficNoOverwriteV63(t *testing.T) {
	tr, err := Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	u, err := url.Parse("http://lab.local:5101/api/example")
	if err != nil {
		t.Fatal(err)
	}
	rq := requestView{method: "GET", url: u, proto: "HTTP/1.1", header: http.Header{}}
	rs := responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte("original response")}
	tr.recordViews(rq, rs, nil)
	if err := tr.RecordExternal(ExternalExchange{Method: "GET", URL: u.String(), Status: 200, ResponseBody: "external response"}); err != nil {
		t.Fatal(err)
	}
	if _, err := tr.recordStreamStart(rq, rs, "sse", nil); err != nil {
		t.Fatal(err)
	}
	var n int
	if err := tr.db.QueryRow(`SELECT count(DISTINCT id) FROM exchanges`).Scan(&n); err != nil || n != 3 {
		t.Fatalf("capture paths: %d %v", n, err)
	}
	id := "legacy-test-id"
	insert := func(body string) error {
		return tr.insertExchange(id, 1, "lab.local", "GET", "/", "http://lab.local/", 200, "text/plain", 0, len(body), "GET / HTTP/1.1", storedBody{}, "HTTP 200", storedBody{inline: []byte(body), index: body})
	}
	if err := insert("first body"); err != nil {
		t.Fatal(err)
	}
	if _, err := tr.db.Exec(`UPDATE exchanges SET crawl_project_id='p',crawl_task_id='13',crawl_session_id='s',crawl_account_tag='alice',crawl_role_tag='user',crawl_proxy_port=8093,crawl_target_origin='http://lab.local:5101' WHERE id=?`, id); err != nil {
		t.Fatal(err)
	}
	if err := insert("replacement body"); err == nil {
		t.Fatal("duplicate ID accepted")
	}
	var body, session string
	if err := tr.db.QueryRow(`SELECT CAST(b.resp_body AS TEXT), e.crawl_session_id FROM exchange_bodies b JOIN exchanges e ON e.id=b.id WHERE e.id=?`, id).Scan(&body, &session); err != nil {
		t.Fatal(err)
	}
	if body != "first body" || session != "s" {
		t.Fatal("duplicate changed original body or ownership")
	}
	t.Log("PASS: HTTP, external, stream capture; duplicate ID cannot replace existing body or ownership")
}
