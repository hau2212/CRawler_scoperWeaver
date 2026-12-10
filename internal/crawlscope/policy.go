package crawlscope

import (
	"net/url"
	"strings"
)

type RequestPolicy struct {
	AllowedOrigins   []string
	AllowedMethods   []string
	AllowedPostPaths []string
	// WritePolicy: "" or "read_only" = GET/HEAD + POST to AllowedPostPaths;
	// "lab_full" = every method in AllowedMethods on every in-scope path.
	WritePolicy string
}

// safeWritePath rejects encoded, backslash, doubled-slash and dot segments.
func safeWritePath(u *url.URL) bool {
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

	return true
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

	case "PUT", "PATCH", "DELETE", "OPTIONS":
		return p.WritePolicy == WritePolicyLabFull && safeWritePath(u)

	case "POST":

		if !safeWritePath(u) {
			return false
		}

		if p.WritePolicy == WritePolicyLabFull {
			return true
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
