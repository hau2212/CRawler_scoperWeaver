package server

import (
	"encoding/json"
	"fmt"
	"github.com/Autumn-27/artex/internal/crawlscope"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
)

type CrawlBinding struct {
	TaskID     string `json:"task_id"`
	ProjectID  string `json:"project_id"`
	SessionID  string `json:"session_id"`
	AccountTag string `json:"account_tag"`
	RoleTag    string `json:"role_tag"`
	ProxyURL   string `json:"proxy_url"`
	TargetURL  string `json:"target_url"`
}

var crawlIdentifier = regexp.MustCompile(
	`^[A-Za-z0-9_-]{1,128}$`,
)

// V6.2: local HTTP lab origins only. Registration remains operator-controlled.
var crawlLabTarget = regexp.MustCompile(`^http://host\.docker\.internal:(5000|51[0-9]{2})/?$`)

func validCrawlLabTarget(raw string) bool {
	return crawlLabTarget.MatchString(raw)
}

// Dynamic targets require operator-approved project scope.
func validCrawlTarget(raw string) bool {
	if validCrawlLabTarget(raw) {
		return true
	}

	if os.Getenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED") != "1" {
		return false
	}

	origin, err := crawlscope.CanonicalOrigin(raw)

	return err == nil && origin == raw
}

func (b CrawlBinding) Validate() error {
	id, err := strconv.ParseInt(b.TaskID, 10, 64)
	if err != nil || id <= 0 {
		return fmt.Errorf("invalid task ID")
	}

	if !crawlIdentifier.MatchString(b.ProjectID) {
		return fmt.Errorf("invalid project ID")
	}

	if !crawlIdentifier.MatchString(b.SessionID) {
		return fmt.Errorf("invalid session ID")
	}

	if !crawlIdentifier.MatchString(b.AccountTag) {
		return fmt.Errorf("invalid account tag")
	}

	if !crawlIdentifier.MatchString(b.RoleTag) {
		return fmt.Errorf("invalid role tag")
	}

	proxy, err := url.Parse(b.ProxyURL)

	if err != nil ||
		proxy.Scheme != "http" ||
		proxy.Hostname() != "host.docker.internal" ||
		proxy.User != nil ||
		proxy.Path != "" ||
		proxy.RawQuery != "" ||
		proxy.ForceQuery ||
		proxy.Fragment != "" {
		return fmt.Errorf("invalid crawl proxy URL")
	}

	port, err := strconv.Atoi(proxy.Port())

	if err != nil || port < 8081 || port > 8180 {
		return fmt.Errorf("invalid crawl proxy port")
	}

	if !validCrawlTarget(b.TargetURL) {
		return fmt.Errorf("invalid crawl target or dynamic project scope disabled")
	}

	return nil
}

func loadCrawlBinding(
	dir string,
	taskID string,
) (*CrawlBinding, error) {

	id, err := strconv.ParseInt(taskID, 10, 64)

	if err != nil || id <= 0 {
		return nil, fmt.Errorf("invalid task ID")
	}

	path := filepath.Join(
		dir,
		taskID+".json",
	)

	data, err := os.ReadFile(path)

	if err != nil {
		return nil, err
	}

	var binding CrawlBinding

	if err := json.Unmarshal(data, &binding); err != nil {
		return nil, err
	}

	if binding.TaskID != taskID {
		return nil, fmt.Errorf("task binding mismatch")
	}

	if err := binding.Validate(); err != nil {
		return nil, err
	}

	return &binding, nil
}

func saveCrawlBinding(
	dir string,
	binding CrawlBinding,
) error {
	if err := binding.Validate(); err != nil {
		return err
	}

	info, err := os.Lstat(dir)
	if err != nil {
		return err
	}

	if !info.IsDir() || info.Mode().Perm() != 0700 {
		return fmt.Errorf("unsafe crawl binding directory")
	}

	data, err := json.MarshalIndent(binding, "", "  ")
	if err != nil {
		return err
	}

	f, err := os.CreateTemp(dir, ".binding-*.tmp")
	if err != nil {
		return err
	}

	defer os.Remove(f.Name())
	defer f.Close()

	if err := f.Chmod(0600); err != nil {
		return err
	}

	if _, err := f.Write(data); err != nil {
		return err
	}

	if err := f.Sync(); err != nil {
		return err
	}

	if err := f.Close(); err != nil {
		return err
	}

	path := filepath.Join(dir, binding.TaskID+".json")

	if err := os.Link(f.Name(), path); err != nil {
		return fmt.Errorf("publish crawl binding: %w", err)
	}

	return nil
}
