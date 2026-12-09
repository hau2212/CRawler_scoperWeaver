package traffic

import "errors"

var errCrawlHostArchive = errors.New("host contains managed crawl traffic; task-scoped archive required")

// Caller holds wmu. Legacy host archives cannot preserve ownership, so deny
// the entire operation before any export, delete or recovery side effect.
func (t *Traffic) checkCrawlHostArchiveLocked(hosts []string) error {
	for _, host := range hosts {
		var exists bool
		err := t.db.QueryRow(`SELECT EXISTS(SELECT 1 FROM exchanges WHERE host=? AND (crawl_task_id IS NOT NULL OR crawl_session_id IS NOT NULL OR crawl_project_id IS NOT NULL OR crawl_account_tag IS NOT NULL OR crawl_role_tag IS NOT NULL OR crawl_proxy_port IS NOT NULL OR crawl_target_origin IS NOT NULL))`, host).Scan(&exists)
		if err != nil {
			return err
		}
		if exists {
			return errCrawlHostArchive
		}
	}
	return nil
}
