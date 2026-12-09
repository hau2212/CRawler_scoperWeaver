package server

import (
	"fmt"
	"os"
	"strings"

	"github.com/Autumn-27/artex/traffic"
)

func crawlRuntimeRequestPolicy(
	dataDir string,
) traffic.CrawlRequestPolicy {

	return func(
		identity traffic.CrawlProofIdentity,
		method string,
		origin string,
		uri string,
	) error {

		if identity.TargetOrigin != origin {
			return fmt.Errorf("request origin mismatch")
		}

		// Preserve the existing legacy HTTP lab restrictions.
		if os.Getenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED") != "1" {

			if !validCrawlLabTarget(origin) {
				return fmt.Errorf("project policy required")
			}

			path := strings.SplitN(uri, "?", 2)[0]

			if method == "GET" ||
				(method == "POST" &&
					(path == "/login" || path == "/logout")) {
				return nil
			}

			return fmt.Errorf("legacy operation rejected")
		}

		cfg, err := loadCrawlProjectConfig(dataDir)
		if err != nil {
			return err
		}

		policy, err := cfg.ResolvePolicy(identity.ProjectID)
		if err != nil {
			return err
		}

		return validateCrawlRequestPolicy(
			policy,
			origin,
			method,
			uri,
		)
	}
}
