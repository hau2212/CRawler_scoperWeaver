package apiinventory

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

const UIObservationToolName = "record_ui_observation"
const maxObservationBytes = 512 << 10
const maxObservationAgeMS = int64(30 * 60 * 1000)

var badObservation = errors.New("invalid or unavailable UI observation")
var obsMethod = regexp.MustCompile(`^[A-Z]{1,16}$`)
var obsResource = regexp.MustCompile(`^[a-z]{1,32}$`)

type UIObservedRequest struct {
	Sequence     int    `json:"sequence"`
	Method       string `json:"method"`
	Path         string `json:"path"`
	ResourceType string `json:"resource_type"`
	ObservedAtMS int64  `json:"observed_at_ms"`
	Phase        string `json:"phase"`
	Status       *int   `json:"status"`
	Failed       bool   `json:"failed"`
}

type UIBrowserObservation struct {
	Version            int                 `json:"version"`
	Source             string              `json:"source"`
	CorrelationStatus  string              `json:"correlation_status"`
	ActionID           string              `json:"action_id"`
	BrowserSession     string              `json:"browser_session"`
	TargetOrigin       string              `json:"target_origin"`
	ActionType         string              `json:"action_type"`
	ActionStatus       string              `json:"action_status"`
	BeforePath         *string             `json:"before_path"`
	AfterPath          *string             `json:"after_path"`
	StartedAtMS        *int64              `json:"started_at_ms"`
	ActionEndedAtMS    *int64              `json:"action_ended_at_ms"`
	EndedAtMS          *int64              `json:"ended_at_ms"`
	DroppedRequests    int                 `json:"dropped_requests"`
	OutOfScopeRequests int                 `json:"out_of_scope_requests"`
	Requests           []UIObservedRequest `json:"requests"`
}

type UIObservationRecord struct {
	Scope        UIActionScope        `json:"scope"`
	ReceivedAtMS int64                `json:"received_at_ms"`
	Observation  UIBrowserObservation `json:"observation"`
}

// Reject unknown, duplicate, case-variant and missing fields before typed decode.
func observationObject(raw []byte, fields []string, nullable map[string]bool) (map[string]json.RawMessage, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	tok, e := dec.Token()
	if e != nil || tok != json.Delim('{') {
		return nil, badObservation
	}
	allowed := map[string]bool{}
	for _, k := range fields {
		allowed[k] = true
	}
	out := map[string]json.RawMessage{}
	for dec.More() {
		tok, e = dec.Token()
		k, ok := tok.(string)
		if e != nil || !ok || !allowed[k] || out[k] != nil {
			return nil, badObservation
		}
		var v json.RawMessage
		if dec.Decode(&v) != nil || (bytes.Equal(bytes.TrimSpace(v), []byte("null")) && !nullable[k]) {
			return nil, badObservation
		}
		out[k] = v
	}
	tok, e = dec.Token()
	if e != nil || tok != json.Delim('}') || len(out) != len(fields) {
		return nil, badObservation
	}
	if _, e = dec.Token(); e != io.EOF {
		return nil, badObservation
	}
	return out, nil
}

var observationFields = []string{"version", "source", "correlation_status", "action_id", "browser_session", "target_origin", "action_type", "action_status", "before_path", "after_path", "started_at_ms", "action_ended_at_ms", "ended_at_ms", "dropped_requests", "out_of_scope_requests", "requests"}
var requestFields = []string{"sequence", "method", "path", "resource_type", "observed_at_ms", "phase", "status", "failed"}

func DecodeUIBrowserObservation(raw []byte) (UIBrowserObservation, error) {
	var o UIBrowserObservation
	if len(raw) == 0 || len(raw) > maxObservationBytes || !utf8.Valid(raw) {
		return o, badObservation
	}
	obj, e := observationObject(raw, observationFields, map[string]bool{"before_path": true, "after_path": true, "started_at_ms": true, "action_ended_at_ms": true, "ended_at_ms": true})
	if e != nil {
		return o, e
	}
	var requests []json.RawMessage
	if json.Unmarshal(obj["requests"], &requests) != nil || len(requests) > 200 {
		return o, badObservation
	}
	for _, r := range requests {
		if _, e := observationObject(r, requestFields, map[string]bool{"status": true}); e != nil {
			return o, e
		}
	}
	if json.Unmarshal(raw, &o) != nil {
		return UIBrowserObservation{}, badObservation
	}
	if o.Version != 1 || o.Source != "agent_browser_observation" || o.CorrelationStatus != "unverified" || !actionIDPattern.MatchString(o.ActionID) || !browserSessionToken.MatchString(o.BrowserSession) || (o.ActionType != "click" && o.ActionType != "navigate") || o.DroppedRequests < 0 || o.OutOfScopeRequests < 0 || o.DroppedRequests > 1000000 || o.OutOfScopeRequests > 1000000 {
		return UIBrowserObservation{}, badObservation
	}
	if o.ActionStatus != "completed" && o.ActionStatus != "failed" && o.ActionStatus != "scope_mismatch" {
		return UIBrowserObservation{}, badObservation
	}
	for _, p := range []*string{o.BeforePath, o.AfterPath} {
		if p != nil && !validObservationPath(*p) {
			return UIBrowserObservation{}, badObservation
		}
	}
	if o.StartedAtMS == nil || o.ActionEndedAtMS == nil || o.EndedAtMS == nil { // helper rejects a page outside scope before acting
		if o.ActionStatus != "scope_mismatch" || o.StartedAtMS != nil || o.ActionEndedAtMS != nil || o.EndedAtMS != nil || len(o.Requests) != 0 || o.BeforePath != nil || o.AfterPath != nil {
			return UIBrowserObservation{}, badObservation
		}
	} else {
		start, actionEnd, end := *o.StartedAtMS, *o.ActionEndedAtMS, *o.EndedAtMS
		if start <= 0 || actionEnd < start || end < actionEnd || end-start > 60000 || (o.ActionStatus == "completed" && o.AfterPath == nil) || (o.ActionType == "click" && o.BeforePath == nil) {
			return UIBrowserObservation{}, badObservation
		}
		for i, r := range o.Requests {
			if r.Sequence != i+1 || !obsMethod.MatchString(r.Method) || !obsResource.MatchString(r.ResourceType) || !validObservationPath(r.Path) || r.ObservedAtMS < start || r.ObservedAtMS > end || (r.Phase != "action" && r.Phase != "settle") || (r.Status != nil && (*r.Status < 100 || *r.Status > 599)) {
				return UIBrowserObservation{}, badObservation
			}
		}
	}
	return o, nil
}
func validObservationPath(p string) bool {
	if len(p) == 0 || len(p) > 8192 || !strings.HasPrefix(p, "/") || strings.HasPrefix(p, "//") || strings.ContainsAny(p, "?#\\") || !utf8.ValidString(p) {
		return false
	}
	for _, r := range p {
		if unicode.IsControl(r) || unicode.Is(unicode.Cf, r) || unicode.IsSpace(r) {
			return false
		}
	}
	return true
}

// Store only unverified, agent-reported observations. The declaration and
// expected scope come from the server. No traffic binding is made here.
func SaveUIBrowserObservation(root string, scope UIActionScope, raw []byte) (UIObservationRecord, error) {
	var zero UIObservationRecord
	o, e := DecodeUIBrowserObservation(raw)
	if e != nil || validateUIActionScope(scope) != nil || o.BrowserSession != scope.BrowserSession || o.TargetOrigin != scope.Owner.TargetOrigin {
		return zero, badObservation
	}
	actionStoreMu.Lock()
	defer actionStoreMu.Unlock()
	dir := filepath.Join(root, scope.Owner.TaskID)
	if !privateActionDir(root) || !privateActionDir(dir) {
		return zero, badObservation
	}
	p := filepath.Join(dir, o.ActionID+".json")
	st, e := os.Lstat(p)
	if e != nil || !st.Mode().IsRegular() || st.Mode().Perm() != 0600 || st.Size() > 32768 {
		return zero, badObservation
	}
	b, e := os.ReadFile(p)
	if e != nil || len(b) > 32768 {
		return zero, badObservation
	}
	var a UIActionDeclaration
	if json.Unmarshal(b, &a) != nil || a.Scope != scope || a.ActionID != o.ActionID || a.Status != "declared" || a.ActionType != o.ActionType {
		return zero, badObservation
	}
	now := time.Now().UnixMilli()
	if a.DeclaredAtMS <= 0 || now < a.DeclaredAtMS || now-a.DeclaredAtMS > maxObservationAgeMS {
		return zero, badObservation
	}
	if o.StartedAtMS != nil && (*o.StartedAtMS < a.DeclaredAtMS-2000 || *o.EndedAtMS > now+2000) {
		return zero, badObservation
	}
	rec := UIObservationRecord{Scope: scope, ReceivedAtMS: now, Observation: o}
	data, e := json.Marshal(rec)
	if e != nil || len(data) > maxObservationBytes+4096 {
		return zero, badObservation
	}
	// Separate subdirectory avoids consuming the declaration's action-count quota.
	obsDir := filepath.Join(dir, "observations")
	if e = os.Mkdir(obsDir, 0700); e != nil && !os.IsExist(e) {
		return zero, badObservation
	}
	if !privateActionDir(obsDir) {
		return zero, badObservation
	}
	f, e := os.CreateTemp(obsDir, ".pending-")
	if e != nil {
		return zero, badObservation
	}
	tmp := f.Name()
	defer os.Remove(tmp)
	_, we := f.Write(data)
	se := f.Sync()
	ce := f.Close()
	if we != nil || se != nil || ce != nil {
		return zero, badObservation
	}
	if os.Link(tmp, filepath.Join(obsDir, o.ActionID+".json")) != nil {
		return zero, badObservation
	}
	if os.Remove(tmp) != nil {
		return zero, badObservation
	}
	for _, d := range []string{obsDir, dir} {
		f, e := os.Open(d)
		if e != nil {
			return zero, badObservation
		}
		e = f.Sync()
		ce = f.Close()
		if e != nil || ce != nil {
			return zero, badObservation
		}
	}
	return rec, nil
}

// Keep the tool envelope simple: the exact helper JSON is passed as a string,
// with strict validation of both the envelope and all nested fields.
func DecodeUIObservationToolInput(raw []byte) ([]byte, error) {
	if len(raw) > 2*maxObservationBytes+4096 || !utf8.Valid(raw) {
		return nil, badObservation
	}
	m, e := observationObject(raw, []string{"observation_json"}, nil)
	if e != nil {
		return nil, e
	}
	var s string
	if json.Unmarshal(m["observation_json"], &s) != nil || len(s) > maxObservationBytes {
		return nil, badObservation
	}
	if _, e = DecodeUIBrowserObservation([]byte(s)); e != nil {
		return nil, e
	}
	return []byte(s), nil
}
