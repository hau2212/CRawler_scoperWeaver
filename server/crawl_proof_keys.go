package server

import (
	"errors"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

// resolveCrawlProofIdentity is an operator-side lookup, never a tool argument.
// It does not yet activate any proxy hook or grant access to captured traffic.
// V6.2 has a bounded permanent port ledger; scan its protected binding files
// for exactly one matching session. Replace with an indexed lookup if scaled.
func resolveCrawlProofIdentity(dataDir, sessionID, origin string) (*CrawlBinding, *CrawlSession, []byte, error) {
	bad := errors.New("crawl proof identity unavailable")
	if !crawlIdentifier.MatchString(sessionID) || !validCrawlTarget(origin) || strings.HasSuffix(origin, "/") {
		return nil, nil, nil, bad
	}
	sd := filepath.Join(dataDir, "crawl-sessions")
	session, err := loadCrawlSession(sd, sessionID)
	if err != nil || strings.TrimSuffix(session.TargetURL, "/") != origin {
		return nil, nil, nil, bad
	}
	rd := filepath.Join(dataDir, "crawl-reservations")
	if !crawlPrivateDir(rd) || !crawlPrivateFile(filepath.Join(rd, sessionID+".lock"), 0) {
		return nil, nil, nil, bad
	}
	bd := filepath.Join(dataDir, "crawl-bindings")
	if !crawlPrivateDir(bd) {
		return nil, nil, nil, bad
	}
	entries, err := os.ReadDir(bd)
	if err != nil || len(entries) > 4096 {
		return nil, nil, nil, bad
	}
	var match *CrawlBinding
	for _, entry := range entries {
		name := entry.Name()
		if !strings.HasSuffix(name, ".json") {
			continue
		}
		id := strings.TrimSuffix(name, ".json")
		n, err := strconv.ParseInt(id, 10, 64)
		if err != nil || n <= 0 || strconv.FormatInt(n, 10) != id || !crawlPrivateFile(filepath.Join(bd, name), 16384) {
			return nil, nil, nil, bad
		}
		binding, err := loadCrawlBinding(bd, id)
		if err != nil {
			return nil, nil, nil, bad
		}
		if binding.SessionID != sessionID {
			continue
		}
		if match != nil || session.ToBinding(id) != *binding {
			return nil, nil, nil, bad
		}
		match = binding
	}
	if match == nil {
		return nil, nil, nil, bad
	}

	if err := enforceRuntimeProjectPolicy(
		dataDir, *match,
	); err != nil {
		return nil, nil, nil, bad
	}

	kd := filepath.Join(dataDir, "crawl-proof-keys")

	path := filepath.Join(kd, sessionID+".key")
	if !crawlPrivateDir(kd) || !crawlPrivateFile(path, 32) {
		return nil, nil, nil, bad
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, nil, nil, bad
	}
	defer f.Close()
	key, err := io.ReadAll(io.LimitReader(f, 33))
	if err != nil || len(key) != 32 {
		return nil, nil, nil, bad
	}
	return match, session, key, nil
}

func crawlPrivateDir(path string) bool {
	st, err := os.Lstat(path)
	return err == nil && st.IsDir() && st.Mode().Perm() == 0700
}

func crawlPrivateFile(path string, max int64) bool {
	st, err := os.Lstat(path)
	return err == nil && st.Mode().IsRegular() && st.Mode().Perm() == 0600 && st.Size() <= max
}
