package apiinventory

import (
	"errors"
	"github.com/Autumn-27/artex/internal/crawlscope"
	"net/url"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

var identifier = regexp.MustCompile(`^[A-Za-z0-9_-]{1,128}$`)
var methodToken = regexp.MustCompile("^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,32}$")

// originOf normalizes HTTP and HTTPS exchange origins.
// Authorization remains the responsibility of the capture layer.
func originOf(u *url.URL) (string, error) {
	if u == nil ||
		u.User != nil ||
		u.Opaque != "" ||
		u.Fragment != "" ||
		u.RawFragment != "" {
		return "", errors.New("invalid exchange origin")
	}

	return crawlscope.CanonicalOrigin(
		u.Scheme + "://" + u.Host,
	)
}

// BuildObservation creates one exact-path observation. It never uses guessed
// URL templates, query values, body data, credentials or header tags.
// The adapter must still verify the ownership's provenance in V6.4.6.
func BuildObservation(in Input) (Observation, error) {
	var out Observation
	o := in.Owner
	if !identifier.MatchString(o.ProjectID) || !identifier.MatchString(o.SessionID) ||
		!identifier.MatchString(o.AccountTag) || !identifier.MatchString(o.RoleTag) ||
		o.ProxyPort < 8081 || o.ProxyPort > 8180 {
		return out, errors.New("missing or invalid managed ownership")
	}
	task, err := strconv.ParseInt(o.TaskID, 10, 64)
	if err != nil || task <= 0 || strconv.FormatInt(task, 10) != o.TaskID {
		return out, errors.New("invalid task identity")
	}
	if strings.TrimSpace(in.TrafficID) == "" || len(in.TrafficID) > 256 || in.Timestamp < 0 ||
		!methodToken.MatchString(in.Method) || len(in.URL) > 16384 || strings.Contains(in.URL, "#") {
		return out, errors.New("invalid exchange metadata")
	}
	if in.Status != 0 && (in.Status < 100 || in.Status > 599) {
		return out, errors.New("invalid response status")
	}
	registered, err := url.Parse(o.TargetOrigin)
	if err != nil || (registered.Path != "" && registered.Path != "/") || registered.RawPath != "" || registered.RawQuery != "" || registered.ForceQuery || strings.Contains(o.TargetOrigin, "#") {
		return out, errors.New("invalid registered origin")
	}
	origin, err := originOf(registered)
	if err != nil {
		return out, err
	}
	u, err := url.Parse(in.URL)
	if err != nil {
		return out, errors.New("invalid exchange URL")
	}
	actual, err := originOf(u)
	if err != nil || actual != origin {
		return out, errors.New("exchange origin mismatch")
	}
	// Preserve case, trailing slashes, encoded separators and dot segments:
	// normalizing them prematurely could merge distinct server routes.
	path := u.EscapedPath()
	if path == "" {
		path = "/"
	}
	q, err := url.ParseQuery(u.RawQuery)
	if err != nil {
		return out, errors.New("invalid query encoding")
	}
	names := make([]string, 0, len(q))
	for k := range q {
		names = append(names, k)
	}
	sort.Strings(names)
	m := mediaType(in.ContentType)
	class, reason := classify(path, m, in.Status)
	// HTTP method tokens are case-sensitive; preserve them rather than
	// silently merging a nonstandard lower-case method with an upper-case one.
	o.TargetOrigin = origin
	return Observation{
		Key:       EndpointKey{ProjectID: o.ProjectID, Origin: origin, Method: in.Method, Path: path},
		TrafficID: in.TrafficID, Timestamp: in.Timestamp, Owner: o, Status: in.Status,
		ContentType: m, Rewritten: in.Rewritten, Class: class, Reason: reason,
		QueryNames: names, TriggerStatus: "unknown",
	}, nil
}
