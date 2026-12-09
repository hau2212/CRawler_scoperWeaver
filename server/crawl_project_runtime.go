package server

import (
	"fmt"
	"os"
	"path/filepath"

	"github.com/Autumn-27/artex/internal/crawlscope"
)

// loadCrawlProjectConfig loads operator-managed project policy.
func loadCrawlProjectConfig(
	dataDir string,
) (*crawlscope.Config, error) {

	dir := filepath.Join(dataDir, "crawl-projects")
	path := filepath.Join(dir, "projects.json")

	if !crawlProjectConfigDir(dir) {
		return nil, fmt.Errorf(
			"unsafe project configuration directory",
		)
	}

	if !crawlProjectConfigFile(path) {
		return nil, fmt.Errorf(
			"unsafe project configuration file",
		)
	}

	return crawlscope.LoadConfig(path)
}

// validateRuntimeProjectPolicy checks an existing binding
// against the operator-approved project configuration.
func validateRuntimeProjectPolicy(
	dataDir string,
	binding CrawlBinding,
) error {

	cfg, err := loadCrawlProjectConfig(dataDir)

	if err != nil {
		return err
	}

	return binding.ValidateProjectScope(cfg)
}

func enforceRuntimeProjectPolicy(
	dataDir string,
	binding CrawlBinding,
) error {

	if os.Getenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED") != "1" {
		if !validCrawlLabTarget(binding.TargetURL) {
			return fmt.Errorf("dynamic target requires project scope enforcement")
		}
		return nil
	}

	return validateRuntimeProjectPolicy(dataDir, binding)
}

func crawlProjectConfigDir(path string) bool {
	st, err := os.Lstat(path)
	if err != nil || !st.IsDir() {
		return false
	}

	mode := st.Mode().Perm()
	return mode == 0700 || mode == 0710
}

func crawlProjectConfigFile(path string) bool {
	st, err := os.Lstat(path)
	if err != nil || !st.Mode().IsRegular() {
		return false
	}

	mode := st.Mode().Perm()

	return (mode == 0600 || mode == 0640) &&
		st.Size() <= 1<<20
}
