package apiinventory

import (
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

const UIActionToolName = "record_ui_action"
const UIActionToolDescription = "Declare a short business name and observed navigation path for one intended UI action within your assigned managed browser. This only records a label; it does not execute the action or prove an HTTP request. Never include credentials, typed values, tokens, personal data, URLs with secrets, or guessed actions. Use the visible UI context."

// UIActionDraft contains only model-provided labels, never an identity, a
// traffic ID, a timestamp, or a claim of verified execution.
type UIActionDraft struct {
	TriggerName string   `json:"trigger_name"`
	TriggerPath []string `json:"trigger_path"`
	ActionType  string   `json:"action_type"`
	ElementText string   `json:"element_text,omitempty"`
}

// UIActionScope must be resolved by the server from the current task and
// worker. It must not be deserialized from agent tool arguments.
type UIActionScope struct {
	Owner          Ownership `json:"owner"`
	IntentID       int64     `json:"intent_id,string"`
	BrowserSession string    `json:"browser_session"`
}

// UIActionDeclaration is NOT evidence that a UI action occurred.
type UIActionDeclaration struct {
	UIActionDraft
	Scope        UIActionScope `json:"scope"`
	ActionID     string        `json:"action_id"`
	DeclaredAtMS int64         `json:"declared_at_ms"`
	Status       string        `json:"status"`
}

func UIActionInputSchema() map[string]any {
	return map[string]any{"type": "object", "additionalProperties": false,
		"required": []string{"trigger_name", "trigger_path", "action_type"},
		"properties": map[string]any{
			"trigger_name": map[string]any{"type": "string", "minLength": 1, "maxLength": 120},
			"trigger_path": map[string]any{"type": "array", "minItems": 1, "maxItems": 16, "items": map[string]any{"type": "string", "minLength": 1, "maxLength": 120}},
			"action_type":  map[string]any{"type": "string", "enum": []string{"navigate", "click", "submit", "select", "press", "fill", "check", "hover", "reload", "back", "forward"}},
			"element_text": map[string]any{"type": "string", "maxLength": 160},
		},
	}
}

// DecodeUIActionDraft rejects unknown and duplicate keys, including attempts
// to submit server-owned fields or pre-verified evidence. Errors are generic
// so untrusted or accidentally sensitive values are not echoed into logs.
func DecodeUIActionDraft(raw []byte) (UIActionDraft, error) {
	var d UIActionDraft
	bad := errors.New("invalid UI action declaration")
	if len(raw) == 0 || len(raw) > 16384 || !utf8.Valid(raw) {
		return d, bad
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	tok, err := dec.Token()
	if err != nil || tok != json.Delim('{') {
		return d, bad
	}
	seen := map[string]bool{}
	for dec.More() {
		tok, err = dec.Token()
		k, ok := tok.(string)
		if err != nil || !ok || seen[k] {
			return UIActionDraft{}, bad
		}
		seen[k] = true
		var val json.RawMessage
		if dec.Decode(&val) != nil || bytes.Equal(bytes.TrimSpace(val), []byte("null")) {
			return UIActionDraft{}, bad
		}
		switch k {
		case "trigger_name":
			err = json.Unmarshal(val, &d.TriggerName)
		case "trigger_path":
			err = json.Unmarshal(val, &d.TriggerPath)
		case "action_type":
			err = json.Unmarshal(val, &d.ActionType)
		case "element_text":
			err = json.Unmarshal(val, &d.ElementText)
		default:
			return UIActionDraft{}, bad
		}
		if err != nil {
			return UIActionDraft{}, bad
		}
	}
	tok, err = dec.Token()
	if err != nil || tok != json.Delim('}') {
		return UIActionDraft{}, bad
	}
	if _, err = dec.Token(); err != io.EOF {
		return UIActionDraft{}, bad
	}
	if !seen["trigger_name"] || !seen["trigger_path"] || !seen["action_type"] {
		return UIActionDraft{}, bad
	}
	d.TriggerName = strings.TrimSpace(d.TriggerName)
	d.ElementText = strings.TrimSpace(d.ElementText)
	if !validUILabel(d.TriggerName, 120, false) || !validUILabel(d.ElementText, 160, true) || len(d.TriggerPath) == 0 || len(d.TriggerPath) > 16 {
		return UIActionDraft{}, bad
	}
	for i, s := range d.TriggerPath {
		d.TriggerPath[i] = strings.TrimSpace(s)
		if !validUILabel(d.TriggerPath[i], 120, false) {
			return UIActionDraft{}, bad
		}
	}
	switch d.ActionType {
	case "navigate", "click", "submit", "select", "press", "fill", "check", "hover", "reload", "back", "forward":
	default:
		return UIActionDraft{}, bad
	}
	return d, nil
}

func validUILabel(s string, max int, optional bool) bool {
	if s == "" {
		return optional
	}
	if !utf8.ValidString(s) || utf8.RuneCountInString(s) > max {
		return false
	}
	for _, r := range s {
		if unicode.IsControl(r) || unicode.Is(unicode.Cf, r) || r == utf8.RuneError {
			return false
		}
	}
	return true
}

var browserSessionToken = regexp.MustCompile(`^[A-Za-z0-9_-]{1,256}$`)

func validateUIActionScope(s UIActionScope) error {
	o := s.Owner
	bad := errors.New("managed worker scope unavailable")
	if s.IntentID <= 0 || !identifier.MatchString(o.ProjectID) || !identifier.MatchString(o.SessionID) || !identifier.MatchString(o.AccountTag) || !identifier.MatchString(o.RoleTag) || o.ProxyPort < 8081 || o.ProxyPort > 8180 {
		return bad
	}
	id, e := strconv.ParseInt(o.TaskID, 10, 64)
	if e != nil || id <= 0 || strconv.FormatInt(id, 10) != o.TaskID {
		return bad
	}
	u, e := url.Parse(o.TargetOrigin)
	if e != nil || u.Path != "" || u.RawQuery != "" || u.ForceQuery || strings.Contains(o.TargetOrigin, "#") {
		return bad
	}
	origin, e := originOf(u)
	if e != nil || origin != o.TargetOrigin {
		return bad
	}
	// This checks shape only. The runtime adapter must derive the EXACT worker
	// session (WorkerSessionID), not accept a matching prefix from the model.
	prefix := o.SessionID + "-"
	if !browserSessionToken.MatchString(s.BrowserSession) || !strings.HasPrefix(s.BrowserSession, prefix) || len(s.BrowserSession) <= len(prefix) {
		return bad
	}
	return nil
}

// NewUIActionDeclaration validates the declaration and assigns server-side
// metadata. It does not persist it or bind traffic; the runtime adapter will
// handle durable storage and later evidence matching. Never infer a verified
// action from this function's output alone.
func NewUIActionDeclaration(scope UIActionScope, raw []byte) (UIActionDeclaration, error) {
	if err := validateUIActionScope(scope); err != nil {
		return UIActionDeclaration{}, err
	}
	d, err := DecodeUIActionDraft(raw)
	if err != nil {
		return UIActionDeclaration{}, err
	}
	var b [16]byte
	if _, err = rand.Read(b[:]); err != nil {
		return UIActionDeclaration{}, errors.New("action identity unavailable")
	}
	return UIActionDeclaration{UIActionDraft: d, Scope: scope, ActionID: hex.EncodeToString(b[:]), DeclaredAtMS: time.Now().UnixMilli(), Status: "declared"}, nil
}
