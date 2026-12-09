package crawlscope

import (
	"fmt"
	"net"
	"net/url"
	"strconv"
	"strings"
)

// NormalizeOrigin extracts a canonical HTTP/HTTPS origin.
// Authorization is handled separately by project policy.
func NormalizeOrigin(raw string) (string, error) {
	u, err := url.Parse(raw)
	if err != nil {
		return "", fmt.Errorf("invalid URL")
	}

	scheme := strings.ToLower(u.Scheme)

	if scheme != "http" && scheme != "https" {
		return "", fmt.Errorf("unsupported protocol")
	}

	if u.User != nil || u.Opaque != "" {
		return "", fmt.Errorf("invalid URL authority")
	}

	host := strings.ToLower(u.Hostname())

	if host == "" ||
		strings.ContainsAny(host, " \t\r\n\\%") {
		return "", fmt.Errorf("invalid hostname")
	}

	port := u.Port()

	if port != "" {
		n, err := strconv.Atoi(port)
		if err != nil || n < 1 || n > 65535 {
			return "", fmt.Errorf("invalid port")
		}
		port = strconv.Itoa(n)
	}

	if scheme == "http" && port == "80" {
		port = ""
	}

	if scheme == "https" && port == "443" {
		port = ""
	}

	if port != "" {
		host = net.JoinHostPort(host, port)
	} else if strings.Contains(host, ":") {
		host = "[" + host + "]"
	}

	return scheme + "://" + host, nil
}

// OriginAllowed checks an explicit project allowlist.
// Empty or invalid allowlists are rejected.
func OriginAllowed(target string, allowed []string) bool {
	origin, err := NormalizeOrigin(target)

	if err != nil || len(allowed) == 0 {
		return false
	}

	matched := false

	for _, entry := range allowed {
		u, err := url.Parse(entry)
		if err != nil ||
			(u.Path != "" && u.Path != "/") ||
			u.RawQuery != "" ||
			u.ForceQuery ||
			u.Fragment != "" {
			return false
		}

		canonical, err := NormalizeOrigin(entry)
		if err != nil {
			return false
		}

		if canonical == origin {
			matched = true
		}
	}

	return matched
}
