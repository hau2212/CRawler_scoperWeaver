package server

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"os"
	"path/filepath"
)

func crawlProxyPassword(key []byte, session string) (string, error) {
	if len(key) != 32 || !crawlIdentifier.MatchString(session) {
		return "", errors.New("invalid crawl proxy credential")
	}
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte("ARTEX-CRAWL-PROXY-AUTH-V1\n" + session))
	return hex.EncodeToString(mac.Sum(nil)), nil
}

// Resolve the existing protected proof key only on the control plane.
// The worker receives a distinct derived password, never the proof key.
func loadCrawlProxyPassword(dataDir string, binding *CrawlBinding) (string, error) {
	bad := errors.New("crawl proxy credential unavailable")
	if binding == nil || !crawlIdentifier.MatchString(binding.SessionID) {
		return "", bad
	}
	dir := filepath.Join(dataDir, "crawl-proof-keys")
	path := filepath.Join(dir, binding.SessionID+".key")
	if !crawlPrivateDir(dir) || !crawlPrivateFile(path, 32) {
		return "", bad
	}
	f, err := os.Open(path)
	if err != nil {
		return "", bad
	}
	defer f.Close()
	key, err := io.ReadAll(io.LimitReader(f, 33))
	if err != nil || len(key) != 32 {
		return "", bad
	}
	defer clear(key)
	return crawlProxyPassword(key, binding.SessionID)
}
