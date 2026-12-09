package traffic

import "errors"

var errCrawlUnscopedDelete = errors.New("deletion includes managed crawl traffic; task-scoped deletion required")

// Called with wmu held. Match the exact predicate used by the ensuing delete.
// An incomplete ownership record is protected too. No filesystem or database
// mutation occurs until the check has succeeded.
func (t *Traffic) checkCrawlBulkDeleteLocked(where string, args ...any) error {
	var exists bool
	err := t.db.QueryRow(`SELECT EXISTS(SELECT 1 FROM exchanges WHERE (`+where+`) AND (crawl_task_id IS NOT NULL OR crawl_session_id IS NOT NULL OR crawl_project_id IS NOT NULL OR crawl_account_tag IS NOT NULL OR crawl_role_tag IS NOT NULL OR crawl_proxy_port IS NOT NULL OR crawl_target_origin IS NOT NULL))`, args...).Scan(&exists)
	if err != nil {
		return err
	}
	if exists {
		return errCrawlUnscopedDelete
	}
	return nil
}
