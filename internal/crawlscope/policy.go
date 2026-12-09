package crawlscope

import (
	"net/url"
	"strings"
)

type RequestPolicy struct {
	AllowedOrigins   []string
	AllowedMethods   []string
	AllowedPostPaths []string
}

func (p RequestPolicy) Allows(
	method string,
	target string,
) bool {

	if !OriginAllowed(target, p.AllowedOrigins) {
		return false
	}

	u, err := url.Parse(target)
	if err != nil {
		return false
	}

	if u.User != nil ||
		u.Fragment != "" ||
		u.Opaque != "" {
		return false
	}

	method = strings.ToUpper(method)

	methodAllowed := false

	for _, allowed := range p.AllowedMethods {
		if method == allowed {
			methodAllowed = true
			break
		}
	}

	if !methodAllowed {
		return false
	}

	switch method {

	case "GET", "HEAD":
		return true

	case "POST":

		if u.RawPath != "" ||
			strings.Contains(u.Path, "\\") ||
			strings.Contains(u.Path, "//") {
			return false
		}

		for _, segment := range strings.Split(u.Path, "/") {
			if segment == "." || segment == ".." {
				return false
			}
		}

		for _, path := range p.AllowedPostPaths {
			if path != "" && path == u.Path {
				return true
			}
		}

		return false

	default:
		return false
	}
}
