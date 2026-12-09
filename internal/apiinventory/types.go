package apiinventory

// Input is a metadata-only projection of traffic.ExchangeMeta. The future
// store adapter must source ownership from persisted capture metadata, never
// from user-supplied HTTP headers or an agent's claimed identity.
type Input struct {
	TrafficID   string    `json:"traffic_id"`
	Timestamp   int64     `json:"timestamp"`
	URL         string    `json:"url"`
	Method      string    `json:"method"`
	Status      int       `json:"status"`
	ContentType string    `json:"content_type"`
	Rewritten   bool      `json:"rewritten"`
	Owner       Ownership `json:"owner"`
}

type Ownership struct {
	ProjectID    string `json:"project_id"`
	TaskID       string `json:"task_id"`
	SessionID    string `json:"session_id"`
	AccountTag   string `json:"account_tag"`
	RoleTag      string `json:"role_tag"`
	ProxyPort    int    `json:"proxy_port"`
	TargetOrigin string `json:"target_origin"`
}

type Class string

const (
	APICandidate   Class = "api_candidate"
	Document       Class = "document"
	StaticResource Class = "static_resource"
	Stream         Class = "stream"
	Unknown        Class = "unknown"
)

// EndpointKey is exact in V6.4.1. V6.4.2 may add reviewed route templates.
// Different methods, projects and origins must never share a key.
type EndpointKey struct {
	ProjectID string `json:"project_id"`
	Origin    string `json:"origin"`
	Method    string `json:"method"`
	Path      string `json:"path"`
}

type Observation struct {
	Key           EndpointKey `json:"key"`
	TrafficID     string      `json:"traffic_id"`
	Timestamp     int64       `json:"timestamp"`
	Owner         Ownership   `json:"owner"`
	Status        int         `json:"status"`
	ContentType   string      `json:"content_type"`
	Rewritten     bool        `json:"rewritten"`
	Class         Class       `json:"class"`
	Reason        string      `json:"reason"`
	QueryNames    []string    `json:"query_names"`
	TriggerStatus string      `json:"trigger_status"`
}
