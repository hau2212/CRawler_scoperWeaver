package server

import (
	"fmt"
	"net/url"

	"github.com/Autumn-27/artex/internal/crawlscope"
)

func validateCrawlRequestPolicy(
	policy crawlscope.RequestPolicy,
	origin string,
	method string,
	uri string,
) error {

	canonical, err := crawlscope.CanonicalOrigin(origin)

	if err != nil || canonical != origin {
		return fmt.Errorf("invalid request origin")
	}

	u, err := url.ParseRequestURI(uri)

	if err != nil ||
		u.IsAbs() ||
		u.Host != "" ||
		u.User != nil ||
		u.Fragment != "" ||
		u.Opaque != "" {
		return fmt.Errorf("invalid request URI")
	}

	if !policy.Allows(method, origin+uri) {
		return fmt.Errorf("request outside approved project policy")
	}

	return nil
}
