//go:build unix

package server

import (
	"fmt"
	"os"
	"path/filepath"
	"syscall"
)

// Keep traffic/_ca traversable for the existing public CA certificate.
// Protect the SQLite file and its sidecars via their parent directory.
func crawlProtectedStorage(dataDir string) []string {
	if dataDir == "" {
		return nil
	}
	paths := []string{"traffic/_index", "traffic/_blobs", "traffic/_delete_staging", "evidence", "crawl-proof-keys", "crawl-bindings", "crawl-sessions", "crawl-reservations", "crawl-ui-actions"}
	for i := range paths {
		paths[i] = filepath.Join(dataDir, paths[i])
	}
	return paths
}

// Do not silently trust a symlink or a directory that the executor can already
// modify. This is a startup permission boundary, not remediation of old data.
func crawlCheckStorageDir(path string, p ExecPrivilege) error {
	fi, err := os.Lstat(path)
	if err != nil {
		return err
	}
	if !fi.IsDir() {
		return fmt.Errorf("unsafe storage directory: %s", path)
	}
	st, ok := fi.Sys().(*syscall.Stat_t)
	if !ok {
		return fmt.Errorf("unknown storage owner: %s", path)
	}
	if why := normaTaskDirExecWrite(fi.Mode().Perm(), st.Uid, st.Gid, p.UID, p.GID); why != "" {
		return fmt.Errorf("unsafe storage directory %s: %s", path, why)
	}
	return nil
}

func prepareCrawlStorage(p ExecPrivilege, dataDir string) error {
	if !p.Enabled {
		return nil
	}
	if p.UID == 0 || dataDir == "" {
		return fmt.Errorf("invalid crawl storage boundary")
	}
	if err := crawlCheckStorageDir(dataDir, p); err != nil {
		return err
	}
	if failures := replaceableDirFailures([]string{dataDir}, p.UID, p.GID); len(failures) != 0 {
		return fmt.Errorf("%s", failures[0])
	}

	// Dynamic project policies must not be writable by the executor.
	if os.Getenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED") == "1" {
		projectDir := filepath.Join(dataDir, "crawl-projects")

		if err := crawlCheckStorageDir(projectDir, p); err != nil {
			return err
		}

		if !crawlProjectConfigDir(projectDir) ||
			!crawlProjectConfigFile(filepath.Join(projectDir, "projects.json")) {
			return fmt.Errorf("unsafe crawl project policy storage")
		}
	}

	// Parents must be non-writable before their children are created.
	trafficDir := filepath.Join(dataDir, "traffic")
	if err := os.Mkdir(trafficDir, 0755); err != nil && !os.IsExist(err) {
		return err
	}
	if err := crawlCheckStorageDir(trafficDir, p); err != nil {
		return err
	}
	if err := setDirOwner(trafficDir, 0, 0755); err != nil {
		return err
	}
	for _, dir := range crawlProtectedStorage(dataDir) {
		if err := os.Mkdir(dir, 0700); err != nil && !os.IsExist(err) {
			return err
		}
		if err := crawlCheckStorageDir(dir, p); err != nil {
			return err
		}
		if err := setDirOwner(dir, 0, 0700); err != nil {
			return err
		}
	}
	return nil
}
