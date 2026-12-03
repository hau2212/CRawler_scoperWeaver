package server

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
)

type CrawlSession struct {
	SessionID  string `json:"session_id"`
	ProjectID  string `json:"project_id"`
	AccountTag string `json:"account_tag"`
	RoleTag    string `json:"role_tag"`
	ProxyPort  int    `json:"proxy_port"`
	ProxyURL   string `json:"proxy_url"`
	TargetURL  string `json:"target_url"`
	PID        int    `json:"pid"`
}

func (s CrawlSession) ToBinding(taskID string) CrawlBinding {
	return CrawlBinding{
		TaskID:     taskID,
		ProjectID:  s.ProjectID,
		SessionID:  s.SessionID,
		AccountTag: s.AccountTag,
		RoleTag:    s.RoleTag,
		ProxyURL:   s.ProxyURL,
		TargetURL:  s.TargetURL,
	}
}

func (s CrawlSession) Validate() error {
	if err := s.ToBinding("1").Validate(); err != nil {
		return err
	}

	if s.ProxyPort < 8081 || s.ProxyPort > 8180 {
		return fmt.Errorf("invalid session proxy port")
	}

	expected := "http://host.docker.internal:" +
		strconv.Itoa(s.ProxyPort)

	if s.ProxyURL != expected {
		return fmt.Errorf("session proxy URL mismatch")
	}

	if s.PID <= 0 {
		return fmt.Errorf("invalid session PID")
	}

	return nil
}

func loadCrawlSession(
	dir string,
	sessionID string,
) (*CrawlSession, error) {
	if !crawlIdentifier.MatchString(sessionID) {
		return nil, fmt.Errorf("invalid session ID")
	}

	dirInfo, err := os.Lstat(dir)
	if err != nil {
		return nil, err
	}

	if !dirInfo.IsDir() ||
		dirInfo.Mode().Perm() != 0700 {
		return nil, fmt.Errorf("unsafe session directory")
	}

	path := filepath.Join(dir, sessionID+".json")

	info, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}

	if !info.Mode().IsRegular() ||
		info.Mode().Perm() != 0600 {
		return nil, fmt.Errorf("unsafe session file")
	}

	if info.Size() > 16384 {
		return nil, fmt.Errorf("session file too large")
	}

	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}

	var session CrawlSession

	if err := json.Unmarshal(data, &session); err != nil {
		return nil, err
	}

	if session.SessionID != sessionID {
		return nil, fmt.Errorf("session identity mismatch")
	}

	if err := session.Validate(); err != nil {
		return nil, err
	}

	return &session, nil
}
