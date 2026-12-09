package traffic

import (
	"errors"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"testing"
)

func TestCrawlHostArchiveGuardV63(t *testing.T) {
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
		tr.recordViews(requestView{method: "GET", url: u, proto: "HTTP/1.1", crawlOwner: o}, responseView{status: 200, header: http.Header{"Content-Type": {"text/plain"}}, body: []byte("test")}, nil)
	}
	seed(a.TargetOrigin, &a)
	seed(b.TargetOrigin, &b)
	seed(a.TargetOrigin, nil)
	seed("http://legacy.example", nil)
	count := func() int {
		t.Helper()
		var n int
		if err := tr.db.QueryRow(`SELECT COUNT(*) FROM exchanges`).Scan(&n); err != nil {
			t.Fatal(err)
		}
		return n
	}
	if count() != 4 {
		t.Fatal("seed failed")
	}
	hosts := []string{"legacy.example", "host.docker.internal"}
	dest := filepath.Join(t.TempDir(), "export")
	if n, err := tr.ExportHosts(hosts, dest); n != 0 || !errors.Is(err, errCrawlHostArchive) {
		t.Fatal("unsafe archive", n, err)
	}
	if _, err := os.Stat(dest); !os.IsNotExist(err) {
		t.Fatal("denied export created destination", err)
	}
	if stage, err := tr.StageDeleteHostsExactForArchive(hosts, 1, 13); stage != nil || !errors.Is(err, errCrawlHostArchive) {
		if stage != nil {
			_ = stage.Rollback()
		}
		t.Fatal("unsafe archive deletion", err)
	}
	if stage, err := tr.StageDeleteHostsExact(hosts); stage != nil || !errors.Is(err, errCrawlHostArchive) {
		if stage != nil {
			_ = stage.Rollback()
		}
		t.Fatal("unsafe staged deletion", err)
	}
	tr.wmu.Lock()
	err = tr.deleteArchivedHosts(hosts)
	tr.wmu.Unlock()
	if !errors.Is(err, errCrawlHostArchive) || count() != 4 {
		t.Fatal("unsafe recovery deletion", err)
	}
	if n, err := tr.ExportHosts([]string{"legacy.example"}, dest); err != nil || n != 1 {
		t.Fatal("legacy export failed", n, err)
	}
	stage, err := tr.StageDeleteHostsExactForArchive([]string{"legacy.example"}, 2, 13)
	if err != nil {
		t.Fatal(err)
	}
	if err := stage.Rollback(); err != nil {
		t.Fatal(err)
	}
	if count() != 4 {
		t.Fatal("traffic lost")
	}
	t.Log("PASS: mixed-host archive and staged/recovery deletion denied; legacy archive preserved")
}
