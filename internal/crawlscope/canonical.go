package crawlscope

import (
	"fmt"
	"net/url"
)

// CanonicalOrigin validates an origin-only URL.
// It does not authorize access to that origin.
func CanonicalOrigin(raw string) (string, error) {
	u, err := url.Parse(raw)

	if err != nil {
		return "", fmt.Errorf("invalid origin")
	}

	if u.User != nil ||
		u.Opaque != "" ||
		u.Fragment != "" ||
		u.RawFragment != "" ||
		u.RawQuery != "" ||
		u.ForceQuery ||
		u.RawPath != "" ||
		(u.Path != "" && u.Path != "/") {

		return "", fmt.Errorf("invalid origin authority")
	}

	return NormalizeOrigin(raw)
}
