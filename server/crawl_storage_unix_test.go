//go:build unix

package server

import (
	"os"
	"path/filepath"
	"slices"
	"syscall"
	"testing"
)

func TestCrawlStorageProbeSpecV63(t *testing.T) {
	d := t.TempDir()
	p := ExecPrivilege{Enabled: true, UID: 10001, GID: 10001}
	spec := isolationSpec(p, IsolationTargets{DataDir: d})
	for _, name := range []string{"traffic/_index", "traffic/_blobs", "traffic/_delete_staging", "evidence", "crawl-proof-keys", "crawl-bindings", "crawl-sessions", "crawl-reservations"} {
		path := filepath.Join(d, name)
		if !slices.Contains(spec.Unreadable, path) || !slices.Contains(spec.Unwritable, path) {
			t.Fatal("missing probe path", path)
		}
	}
	if slices.Contains(spec.Unreadable, filepath.Join(d, "traffic", "_ca")) {
		t.Fatal("public CA directory must remain reachable")
	}
	t.Log("PASS: protected storage roots included in executor and file-tool probes")
}

func TestCrawlStoragePermissionsV63(t *testing.T) {
	if os.Geteuid() != 0 {
		t.Skip("root required for ownership-changing startup test")
	}
	d := t.TempDir()
	p := ExecPrivilege{Enabled: true, UID: 10001, GID: 10001}
	if err := os.Mkdir(filepath.Join(d, "traffic"), 0755); err != nil {
		t.Fatal(err)
	}
	idx := filepath.Join(d, "traffic", "_index")
	if err := os.Mkdir(idx, 0755); err != nil {
		t.Fatal(err)
	}
	existing := filepath.Join(idx, "index.sqlite")
	if err := os.WriteFile(existing, []byte("fixture"), 0644); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		if err := prepareCrawlStorage(p, d); err != nil {
			t.Fatal(err)
		}
	}
	for _, dir := range crawlProtectedStorage(d) {
		st, err := os.Lstat(dir)
		if err != nil {
			t.Fatal(err)
		}
		owner := st.Sys().(*syscall.Stat_t)
		if !st.IsDir() || st.Mode().Perm() != 0700 || owner.Uid != 0 || owner.Gid != 0 {
			t.Fatal("unsafe protected directory", dir, st.Mode())
		}
	}
	b, err := os.ReadFile(existing)
	if err != nil || string(b) != "fixture" {
		t.Fatal("existing file changed", err)
	}
	if err := os.Remove(filepath.Join(d, "evidence")); err != nil {
		t.Fatal(err)
	}
	other := t.TempDir()
	if err := os.Chmod(other, 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(other, filepath.Join(d, "evidence")); err != nil {
		t.Fatal(err)
	}
	if err := prepareCrawlStorage(p, d); err == nil {
		t.Fatal("symlink accepted")
	}
	st, err := os.Stat(other)
	if err != nil || st.Mode().Perm() != 0755 {
		t.Fatal("symlink target changed", err)
	}
	t.Log("PASS: root-only storage, repeatable startup, original data preserved, symlink denied")
}
