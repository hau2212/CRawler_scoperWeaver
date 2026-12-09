package traffic

import (
	"context"
	"errors"
	actool "github.com/Autumn-27/norma/tool"
	"net/url"
	"strings"
)

// Scope is selected by trusted backend code, never by tool JSON arguments.
// A nil scope is reserved for the existing unscoped operator/legacy factory.
const crawlReadPredicate = `crawl_task_id=? AND crawl_session_id=? AND crawl_project_id=? AND crawl_account_tag=? AND crawl_role_tag=? AND crawl_proxy_port=? AND crawl_target_origin=?`

var errCrawlReadDenied = errors.New("traffic unavailable in this scope")

func (o *crawlOwnership) readArgs() []any {
	return []any{o.TaskID, o.SessionID, o.ProjectID, o.AccountTag, o.RoleTag, o.ProxyPort, o.TargetOrigin}
}

// ToolsForCrawl creates a fixed-scope tool set. The caller must resolve the
// identity from trusted task bindings. Invalid identity cannot fall back to Tools.
func (t *Traffic) ToolsForCrawl(identity CrawlProofIdentity) ([]actool.CoreTool, error) {
	o := crawlOwnership(identity)
	u, err := url.Parse(o.TargetOrigin)
	if err != nil || o.validate(u) != nil || t == nil || t.db == nil {
		return nil, errCrawlReadDenied
	}
	return t.toolsForScope(&o), nil
}

// Called under wmu by scoped detail readers, so normal capture/deletion cannot
// interleave the ownership check with reading the object. Missing and foreign
// objects deliberately have the same error; database errors fail closed too.
func (t *Traffic) checkCrawlRead(o *crawlOwnership, value string, blob bool) error {
	if o == nil {
		return nil
	}
	predicate, args := crawlReadFilter(o)
	q := `SELECT EXISTS(SELECT 1 FROM exchanges WHERE ` + predicate
	if blob {
		value = strings.ToLower(strings.TrimSpace(value))
		if !blobHashRe.MatchString(value) {
			return errCrawlReadDenied
		}
		q += ` AND EXISTS(SELECT 1 FROM blob_refs b WHERE b.exchange_id=exchanges.id AND b.hash=?))`
	} else {
		q += ` AND id=?)`
	}
	var ok bool
	if err := t.db.QueryRow(q, append(args, value)...).Scan(&ok); err != nil || !ok {
		return errCrawlReadDenied
	}
	return nil
}

// CrawlAgentScopeResolver is a trusted backend callback. A nil identity means
// standard agent (unowned traffic only). An error denies the call.
type CrawlAgentScopeResolver func(context.Context) (*CrawlProofIdentity, error)

func (t *Traffic) ToolsForAgent(resolve CrawlAgentScopeResolver) []actool.CoreTool {
	return t.toolsForScopeResolver(nil, func(ctx context.Context) (*crawlOwnership, error) {
		if resolve == nil {
			return nil, errCrawlReadDenied
		}
		identity, err := resolve(ctx)
		if err != nil {
			return nil, errCrawlReadDenied
		}
		if identity == nil {
			return &crawlOwnership{}, nil
		}
		o := crawlOwnership(*identity)
		u, err := url.Parse(o.TargetOrigin)
		if err != nil || o.validate(u) != nil {
			return nil, errCrawlReadDenied
		}
		return &o, nil
	})
}

// nil is reserved for the operator factory. A zero scope is explicit legacy-
// only access for standard agents. Managed scope uses all seven owner fields.
func crawlReadFilter(o *crawlOwnership) (string, []any) {
	if o == nil {
		return "1=1", nil
	}
	if *o == (crawlOwnership{}) {
		return `crawl_task_id IS NULL AND crawl_session_id IS NULL AND crawl_project_id IS NULL AND crawl_account_tag IS NULL AND crawl_role_tag IS NULL AND crawl_proxy_port IS NULL AND crawl_target_origin IS NULL`, nil
	}
	return crawlReadPredicate, o.readArgs()
}
