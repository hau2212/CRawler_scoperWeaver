package server

import (
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"

	"github.com/Autumn-27/artex/agent"
)

func resolveCrawlBinding(
	dataDir string,
	taskID string,
) (*CrawlBinding, error) {

	binding, err := loadCrawlBinding(
		filepath.Join(dataDir, "crawl-bindings"),
		taskID,
	)

	if err != nil {
		return nil, err
	}

	session, err := loadCrawlSession(
		filepath.Join(dataDir, "crawl-sessions"),
		binding.SessionID,
	)

	if err != nil {
		return nil, fmt.Errorf(
			"session validation failed: %w", err,
		)
	}

	if session.ToBinding(taskID) != *binding {
		return nil, fmt.Errorf(
			"session binding mismatch",
		)
	}

	if err := enforceRuntimeProjectPolicy(
		dataDir, *binding,
	); err != nil {
		return nil, fmt.Errorf(
			"project policy rejected: %w", err,
		)
	}

	return binding, nil

}

func (s *Server) configureCrawlWorker(
	t *Task,
	wk *agent.Worker,
) {
	binding, err := resolveCrawlBinding(
		s.m.dir,
		t.ID,
	)

	if err != nil {
		if !errors.Is(err, os.ErrNotExist) {
			log.Printf(
				"[crawl] task=%s runtime rejected: %v",
				t.ID,
				err,
			)
		}
		return
	}

	wk.SetCrawlRuntime(
		binding.ProxyURL,
		binding.SessionID,
	)
	if os.Getenv(crawlUIActionFlag) == "1" && os.Getenv("ARTEX_CRAWL_PROOF_ENABLED") == "1" {
		wk.SetCrawlUIActionRecorder(s.m.recordCrawlUIAction)
		wk.SetCrawlUIObservationRecorder(s.m.recordCrawlUIObservation)
	}
	if os.Getenv("ARTEX_CRAWL_PROXY_AUTH_ENABLED") == "1" {
		password := ""
		if os.Getenv("ARTEX_CRAWL_PROOF_ENABLED") == "1" {
			var authErr error
			password, authErr = loadCrawlProxyPassword(s.m.dir, binding)
			if authErr != nil {
				log.Printf("[crawl] task=%s proxy credential unavailable", t.ID)
			}
		}
		wk.SetCrawlProxyAuth(password)
	}

	log.Printf(
		"[crawl] task=%s session=%s account=%s role=%s proxy=%s",
		t.ID,
		binding.SessionID,
		binding.AccountTag,
		binding.RoleTag,
		binding.ProxyURL,
	)
}
