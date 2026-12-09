package traffic

import (
	"database/sql"
	"fmt"
	"github.com/Autumn-27/artex/internal/crawlscope"
	"net/url"
	"regexp"
	"strconv"
)

// crawlOwnership is internal capture metadata, not a client header or a tool
// argument. Only a future authenticated ingress resolver may populate it in
// production. Legacy/imported exchanges keep nil ownership.
type crawlOwnership struct {
	ProjectID    string
	TaskID       string
	SessionID    string
	AccountTag   string
	RoleTag      string
	ProxyPort    int
	TargetOrigin string
}

var crawlOwnerIdentifier = regexp.MustCompile(`^[A-Za-z0-9_-]{1,128}$`)

func (o *crawlOwnership) validate(u *url.URL) error {
	if o == nil {
		return nil
	}
	for _, value := range []string{o.ProjectID, o.SessionID, o.AccountTag, o.RoleTag} {
		if !crawlOwnerIdentifier.MatchString(value) {
			return fmt.Errorf("invalid crawl ownership identifier")
		}
	}
	id, err := strconv.ParseInt(o.TaskID, 10, 64)
	if err != nil || id <= 0 || strconv.FormatInt(id, 10) != o.TaskID {
		return fmt.Errorf("invalid crawl ownership task")
	}
	if o.ProxyPort < 8081 || o.ProxyPort > 8180 {
		return fmt.Errorf("invalid crawl ownership proxy port")
	}
	if u == nil || u.User != nil || u.Opaque != "" ||
		u.Fragment != "" || u.RawFragment != "" {
		return fmt.Errorf("invalid crawl ownership URL")
	}

	registered, err := crawlscope.CanonicalOrigin(o.TargetOrigin)
	if err != nil || registered != o.TargetOrigin {
		return fmt.Errorf("invalid registered crawl origin")
	}

	actual, err := crawlscope.CanonicalOrigin(
		u.Scheme + "://" + u.Host,
	)

	if err != nil || actual != registered {
		return fmt.Errorf("crawl ownership target mismatch")
	}
	return nil
}

// persistCrawlOwnership runs only inside the transaction that inserted the new
// exchange. A failure aborts the entire capture (metadata, body, FTS, trace).
// It must never be called as an asynchronous backfill or an ownership transfer.
func persistCrawlOwnership(tx *sql.Tx, id string, o *crawlOwnership) error {
	if o == nil {
		return nil
	}
	res, err := tx.Exec(`UPDATE exchanges SET crawl_project_id=?,crawl_task_id=?,crawl_session_id=?,crawl_account_tag=?,crawl_role_tag=?,crawl_proxy_port=?,crawl_target_origin=? WHERE id=? AND crawl_session_id IS NULL`,
		o.ProjectID, o.TaskID, o.SessionID, o.AccountTag, o.RoleTag, o.ProxyPort, o.TargetOrigin, id)
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if n != 1 {
		return fmt.Errorf("crawl ownership requires one new exchange")
	}
	return nil
}
