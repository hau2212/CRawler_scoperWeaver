package server

import (
	"fmt"
	"os"
	"path/filepath"
)

func reserveCrawlSession(
	dir string,
	sessionID string,
) error {

	if !crawlIdentifier.MatchString(sessionID) {
		return fmt.Errorf("invalid session ID")
	}

	info, err := os.Lstat(dir)
	if err != nil {
		return err
	}

	if !info.IsDir() || info.Mode().Perm() != 0700 {
		return fmt.Errorf("unsafe reservation directory")
	}

	path := filepath.Join(dir, sessionID+".lock")

	f, err := os.OpenFile(
		path,
		os.O_WRONLY|os.O_CREATE|os.O_EXCL,
		0600,
	)

	if err != nil {
		return fmt.Errorf("reserve session: %w", err)
	}

	return f.Close()
}
