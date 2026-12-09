package traffic

import (
	"context"
	"errors"

	"github.com/Autumn-27/artex/internal/apiinventory"
)

const maxInventoryTrafficRows = 100000
const maxInventoryMetadataBytes = 64 << 20

// Read all rows for a single exact managed owner in one SQL statement. The
// limit+1 sentinel prevents a partial result from looking like a unique match.
// URL is internal-only metadata; it may contain secrets in query values.
const inventoryInputsSQL = `SELECT id,ts,url,method,COALESCE(status,0),COALESCE(content_type,''),` + rewrittenExistsSQL + `,
 crawl_project_id,crawl_task_id,crawl_session_id,crawl_account_tag,crawl_role_tag,crawl_proxy_port,crawl_target_origin
 FROM exchanges
 WHERE crawl_project_id=? AND crawl_task_id=? AND crawl_session_id=?
 AND crawl_account_tag=? AND crawl_role_tag=? AND crawl_proxy_port=? AND crawl_target_origin=?
 ORDER BY ts ASC,id ASC LIMIT ?`

// ManagedInventoryInputs is an internal server adapter, NOT an authorization
// boundary or public API. Its caller must resolve the owner from trusted task
// state. Never pass untrusted tool arguments as ownership. No headers, body
// reads, replay, migration or writes. Invalid rows fail the whole batch.
func (t *Traffic) ManagedInventoryInputs(ctx context.Context, owner apiinventory.Ownership, limit int) ([]apiinventory.Input, error) {
	if t == nil || t.db == nil || limit < 1 || limit > maxInventoryTrafficRows {
		return nil, errors.New("invalid inventory read")
	}
	probe, err := apiinventory.BuildObservation(apiinventory.Input{TrafficID: "scope-validation", URL: owner.TargetOrigin + "/", Method: "GET", Owner: owner})
	if err != nil || probe.Owner != owner {
		return nil, errors.New("invalid managed inventory scope")
	}
	rows, err := t.db.QueryContext(ctx, inventoryInputsSQL, owner.ProjectID, owner.TaskID, owner.SessionID, owner.AccountTag, owner.RoleTag, owner.ProxyPort, owner.TargetOrigin, limit+1)
	if err != nil {
		return nil, errors.New("inventory metadata query failed")
	}
	defer rows.Close()
	out := make([]apiinventory.Input, 0)
	totalBytes := 0
	for rows.Next() {
		if len(out) == limit {
			return nil, errors.New("inventory traffic limit exceeded; no partial result")
		}
		var in apiinventory.Input
		o := &in.Owner
		if err := rows.Scan(&in.TrafficID, &in.Timestamp, &in.URL, &in.Method, &in.Status, &in.ContentType, &in.Rewritten, &o.ProjectID, &o.TaskID, &o.SessionID, &o.AccountTag, &o.RoleTag, &o.ProxyPort, &o.TargetOrigin); err != nil {
			return nil, errors.New("invalid inventory metadata row")
		}
		if o2, err := apiinventory.BuildObservation(in); err != nil || o2.Owner != owner || in.Owner != owner || in.Timestamp <= 0 || in.Timestamp > 253402300799 {
			return nil, errors.New("invalid managed inventory metadata")
		}
		totalBytes += len(in.URL) + len(in.TrafficID) + len(in.Method) + len(in.ContentType) + len(o.ProjectID) + len(o.TaskID) + len(o.SessionID) + len(o.AccountTag) + len(o.RoleTag) + len(o.TargetOrigin)
		if totalBytes > maxInventoryMetadataBytes {
			return nil, errors.New("inventory metadata byte limit exceeded; no partial result")
		}
		out = append(out, in)
	}
	if rows.Err() != nil {
		return nil, errors.New("inventory metadata read interrupted")
	}
	return out, nil
}

// CorrelateManagedInventory joins a complete, server-loaded batch of competing
// observations with one scoped traffic read. Caller must include every worker's
// observations for this owner. Completeness of pairs is not proven here.
// Candidate matches remain unverified, including unique matches.
func (t *Traffic) CorrelateManagedInventory(ctx context.Context, owner apiinventory.Ownership, pairs []apiinventory.CorrelationInput, limit int) ([]apiinventory.RequestCorrelation, error) {
	if len(pairs) > 4096 {
		return nil, errors.New("correlation action limit exceeded")
	}
	for _, pair := range pairs {
		if pair.Declaration.Scope.Owner != owner || pair.Record.Scope.Owner != owner {
			return nil, errors.New("correlation scope mismatch")
		}
	}
	inputs, err := t.ManagedInventoryInputs(ctx, owner, limit)
	if err != nil {
		return nil, err
	}
	return apiinventory.CorrelateUIRequests(pairs, inputs)
}
