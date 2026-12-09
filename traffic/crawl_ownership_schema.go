package traffic

import (
	"context"
	"database/sql"
	"fmt"
)

// Nullable ownership is deliberate: existing and unverified captures must not
// acquire an owner merely because they share a host or an account header.
// This migration does not assign ownership or authorize any read.
var crawlOwnershipColumns = []struct{ name, ddl string }{
	{"crawl_project_id", `ALTER TABLE exchanges ADD COLUMN crawl_project_id TEXT`},
	{"crawl_task_id", `ALTER TABLE exchanges ADD COLUMN crawl_task_id TEXT`},
	{"crawl_session_id", `ALTER TABLE exchanges ADD COLUMN crawl_session_id TEXT`},
	{"crawl_account_tag", `ALTER TABLE exchanges ADD COLUMN crawl_account_tag TEXT`},
	{"crawl_role_tag", `ALTER TABLE exchanges ADD COLUMN crawl_role_tag TEXT`},
	{"crawl_proxy_port", `ALTER TABLE exchanges ADD COLUMN crawl_proxy_port INTEGER`},
	{"crawl_target_origin", `ALTER TABLE exchanges ADD COLUMN crawl_target_origin TEXT`},
}

const crawlOwnershipIndexes = `
CREATE INDEX IF NOT EXISTS idx_ex_crawl_session_ts ON exchanges(crawl_session_id, ts DESC, id DESC) WHERE crawl_session_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_ex_crawl_task_session ON exchanges(crawl_task_id, crawl_session_id, ts DESC, id DESC) WHERE crawl_session_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_ex_crawl_project_ts ON exchanges(crawl_project_id, ts DESC, id DESC) WHERE crawl_project_id IS NOT NULL;
`

// Both unowned (all NULL) and fully populated rows are valid. A later trusted
// capture path must supply the complete identity in its INSERT transaction.
// This is a shape check, not proof of provenance.
const crawlOwnershipInvalid = `NOT (
 (NEW.crawl_project_id IS NULL AND NEW.crawl_task_id IS NULL AND NEW.crawl_session_id IS NULL AND NEW.crawl_account_tag IS NULL AND NEW.crawl_role_tag IS NULL AND NEW.crawl_proxy_port IS NULL AND NEW.crawl_target_origin IS NULL)
 OR
 (COALESCE(length(trim(NEW.crawl_project_id)),0)>0 AND COALESCE(length(trim(NEW.crawl_task_id)),0)>0 AND COALESCE(length(trim(NEW.crawl_session_id)),0)>0 AND COALESCE(length(trim(NEW.crawl_account_tag)),0)>0 AND COALESCE(length(trim(NEW.crawl_role_tag)),0)>0 AND typeof(NEW.crawl_proxy_port)='integer' AND NEW.crawl_proxy_port BETWEEN 1 AND 65535 AND COALESCE(length(trim(NEW.crawl_target_origin)),0)>0)
)`

const crawlOwnershipInsertGuard = `CREATE TRIGGER IF NOT EXISTS ex_crawl_owner_insert BEFORE INSERT ON exchanges WHEN ` + crawlOwnershipInvalid + ` BEGIN SELECT RAISE(ABORT, 'incomplete crawl ownership'); END;`
const crawlOwnershipUpdateGuard = `CREATE TRIGGER IF NOT EXISTS ex_crawl_owner_update BEFORE UPDATE OF crawl_project_id,crawl_task_id,crawl_session_id,crawl_account_tag,crawl_role_tag,crawl_proxy_port,crawl_target_origin ON exchanges WHEN ` + crawlOwnershipInvalid + ` BEGIN SELECT RAISE(ABORT, 'incomplete crawl ownership'); END;`

// ensureCrawlOwnershipSchema runs after indexSchema on the same pinned
// connection. The additive migration is atomic and repeatable; it never
// rewrites existing captures or infers ownership from their headers.
func ensureCrawlOwnershipSchema(ctx context.Context, conn *sql.Conn) error {
	tx, err := conn.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	rows, err := tx.QueryContext(ctx, `PRAGMA table_info(exchanges)`)
	if err != nil {
		return err
	}
	existing := map[string]string{}
	for rows.Next() {
		var cid, notnull, pk int
		var name, kind string
		var dflt any
		if err := rows.Scan(&cid, &name, &kind, &notnull, &dflt, &pk); err != nil {
			rows.Close()
			return err
		}
		existing[name] = kind
	}
	rows.Close()
	if err := rows.Err(); err != nil {
		return err
	}
	if existing["id"] != "TEXT" {
		return fmt.Errorf("unexpected exchanges schema")
	}
	for _, col := range crawlOwnershipColumns {
		if typ, ok := existing[col.name]; ok {
			want := "TEXT"
			if col.name == "crawl_proxy_port" {
				want = "INTEGER"
			}
			if typ != want {
				return fmt.Errorf("unexpected type for %s: %s", col.name, typ)
			}
			continue
		}
		if _, err := tx.ExecContext(ctx, col.ddl); err != nil {
			return fmt.Errorf("add %s: %w", col.name, err)
		}
	}
	for _, ddl := range []string{crawlOwnershipIndexes, crawlOwnershipInsertGuard, crawlOwnershipUpdateGuard} {
		if _, err := tx.ExecContext(ctx, ddl); err != nil {
			return fmt.Errorf("crawl ownership schema: %w", err)
		}
	}
	return tx.Commit()
}
