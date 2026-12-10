package crawlscope

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"regexp"
)

var projectIDPattern = regexp.MustCompile(
	`^[A-Za-z0-9_-]{1,128}$`,
)

type Defaults struct {
	SupportedProtocols      []string `json:"supported_protocols"`
	AllowedMethods          []string `json:"allowed_methods"`
	VerifyUpstreamTLS       bool     `json:"verify_upstream_tls"`
	EnforceScope            bool     `json:"enforce_scope"`
	ProxyAuthentication     bool     `json:"proxy_authentication"`
	CrawlProof              bool     `json:"crawl_proof"`
	AllowOutOfScopeRedirect bool     `json:"allow_out_of_scope_redirect"`
	AllowDestructiveActions bool     `json:"allow_destructive_actions"`
}

type Project struct {
	Enabled          bool     `json:"enabled"`
	TargetURL        string   `json:"target_url"`
	AllowedOrigins   []string `json:"allowed_origins"`
	AllowedMethods   []string `json:"allowed_methods,omitempty"`
	AllowedPostPaths []string `json:"allowed_post_paths,omitempty"`
	// WritePolicy is "read_only" (default: GET/HEAD plus POST to
	// AllowedPostPaths) or "lab_full" (every crawl method on every in-scope
	// path, for disposable labs). lab_full is a per-project opt-in and is
	// honoured only where LabWritesEnv=1 is also set (see ResolvePolicy).
	WritePolicy string `json:"write_policy,omitempty"`
}

type Config struct {
	SchemaVersion string             `json:"schema_version"`
	Defaults      Defaults           `json:"defaults"`
	Projects      map[string]Project `json:"projects"`
}

func LoadConfig(path string) (*Config, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()

	info, err := f.Stat()
	if err != nil {
		return nil, err
	}

	if info.Size() > 1<<20 {
		return nil, fmt.Errorf("configuration too large")
	}

	decoder := json.NewDecoder(f)
	decoder.DisallowUnknownFields()

	var cfg Config

	if err := decoder.Decode(&cfg); err != nil {
		return nil, err
	}

	var extra any
	if err := decoder.Decode(&extra); err != io.EOF {
		return nil, fmt.Errorf("invalid trailing data")
	}

	if cfg.SchemaVersion != "7.0" {
		return nil, fmt.Errorf("unsupported schema version")
	}

	if !cfg.Defaults.EnforceScope ||
		!cfg.Defaults.VerifyUpstreamTLS ||
		!cfg.Defaults.ProxyAuthentication ||
		!cfg.Defaults.CrawlProof ||
		cfg.Defaults.AllowOutOfScopeRedirect ||
		cfg.Defaults.AllowDestructiveActions {
		return nil, fmt.Errorf("unsafe security defaults")
	}

	if cfg.Projects == nil {
		return nil, fmt.Errorf("missing projects configuration")
	}

	for id, p := range cfg.Projects {
		if !projectIDPattern.MatchString(id) {
			return nil, fmt.Errorf("invalid project ID")
		}

		if !OriginAllowed(p.TargetURL, p.AllowedOrigins) {
			return nil, fmt.Errorf(
				"invalid target scope for project %s", id,
			)
		}

		switch p.WritePolicy {
		case "", WritePolicyReadOnly, WritePolicyLabFull:
		default:
			return nil, fmt.Errorf(
				"invalid write policy for project %s", id,
			)
		}
	}

	return &cfg, nil
}

func (c *Config) ResolveProject(id string) (Project, error) {
	if c == nil {
		return Project{}, fmt.Errorf("configuration unavailable")
	}

	p, exists := c.Projects[id]

	if !exists || !p.Enabled {
		return Project{}, fmt.Errorf("project unavailable")
	}

	p.AllowedOrigins = append(
		[]string(nil), p.AllowedOrigins...,
	)

	return p, nil
}
