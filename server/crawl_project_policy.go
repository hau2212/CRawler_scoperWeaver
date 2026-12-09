package server

import (
	"fmt"
	"net/url"

	"github.com/Autumn-27/artex/internal/crawlscope"
)

// ValidateProjectScope checks the binding against an
// independently loaded operator-approved configuration.
func (b CrawlBinding) ValidateProjectScope(
	cfg *crawlscope.Config,
) error {

	if cfg == nil {
		return fmt.Errorf("project configuration unavailable")
	}

	project, err := cfg.ResolveProject(b.ProjectID)
	if err != nil {
		return err
	}

	policy, err := cfg.ResolvePolicy(b.ProjectID)
	if err != nil {
		return err
	}

	u, err := url.Parse(b.TargetURL)

	if err != nil ||
		u.User != nil ||
		u.RawQuery != "" ||
		u.ForceQuery ||
		u.Fragment != "" ||
		(u.Path != "" && u.Path != "/") {
		return fmt.Errorf("invalid binding target origin")
	}

	target, err := crawlscope.NormalizeOrigin(b.TargetURL)
	if err != nil {
		return err
	}

	expected, err := crawlscope.NormalizeOrigin(
		project.TargetURL,
	)

	if err != nil || target != expected {
		return fmt.Errorf("project target mismatch")
	}

	if !policy.Allows("GET", b.TargetURL) {
		return fmt.Errorf("target outside approved policy")
	}

	return nil
}
