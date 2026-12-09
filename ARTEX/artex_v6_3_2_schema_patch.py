#!/usr/bin/env python3
"""ARTEX V6.3.2: additive SQLite ownership schema; no runtime DB access."""
import argparse
from datetime import datetime
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess

GO = 'package traffic\n\nimport (\n\t"context"\n\t"database/sql"\n\t"fmt"\n)\n\n// Nullable ownership is deliberate: existing and unverified captures must not\n// acquire an owner merely because they share a host or an account header.\n// This migration does not assign ownership or authorize any read.\nvar crawlOwnershipColumns = []struct{ name, ddl string }{\n\t{"crawl_project_id", `ALTER TABLE exchanges ADD COLUMN crawl_project_id TEXT`},\n\t{"crawl_task_id", `ALTER TABLE exchanges ADD COLUMN crawl_task_id TEXT`},\n\t{"crawl_session_id", `ALTER TABLE exchanges ADD COLUMN crawl_session_id TEXT`},\n\t{"crawl_account_tag", `ALTER TABLE exchanges ADD COLUMN crawl_account_tag TEXT`},\n\t{"crawl_role_tag", `ALTER TABLE exchanges ADD COLUMN crawl_role_tag TEXT`},\n\t{"crawl_proxy_port", `ALTER TABLE exchanges ADD COLUMN crawl_proxy_port INTEGER`},\n\t{"crawl_target_origin", `ALTER TABLE exchanges ADD COLUMN crawl_target_origin TEXT`},\n}\n\nconst crawlOwnershipIndexes = `\nCREATE INDEX IF NOT EXISTS idx_ex_crawl_session_ts ON exchanges(crawl_session_id, ts DESC, id DESC) WHERE crawl_session_id IS NOT NULL;\nCREATE INDEX IF NOT EXISTS idx_ex_crawl_task_session ON exchanges(crawl_task_id, crawl_session_id, ts DESC, id DESC) WHERE crawl_session_id IS NOT NULL;\nCREATE INDEX IF NOT EXISTS idx_ex_crawl_project_ts ON exchanges(crawl_project_id, ts DESC, id DESC) WHERE crawl_project_id IS NOT NULL;\n`\n\n// Both unowned (all NULL) and fully populated rows are valid. A later trusted\n// capture path must supply the complete identity in its INSERT transaction.\n// This is a shape check, not proof of provenance.\nconst crawlOwnershipInvalid = `NOT (\n (NEW.crawl_project_id IS NULL AND NEW.crawl_task_id IS NULL AND NEW.crawl_session_id IS NULL AND NEW.crawl_account_tag IS NULL AND NEW.crawl_role_tag IS NULL AND NEW.crawl_proxy_port IS NULL AND NEW.crawl_target_origin IS NULL)\n OR\n (COALESCE(length(trim(NEW.crawl_project_id)),0)>0 AND COALESCE(length(trim(NEW.crawl_task_id)),0)>0 AND COALESCE(length(trim(NEW.crawl_session_id)),0)>0 AND COALESCE(length(trim(NEW.crawl_account_tag)),0)>0 AND COALESCE(length(trim(NEW.crawl_role_tag)),0)>0 AND typeof(NEW.crawl_proxy_port)=\'integer\' AND NEW.crawl_proxy_port BETWEEN 1 AND 65535 AND COALESCE(length(trim(NEW.crawl_target_origin)),0)>0)\n)`\n\nconst crawlOwnershipInsertGuard = `CREATE TRIGGER IF NOT EXISTS ex_crawl_owner_insert BEFORE INSERT ON exchanges WHEN ` + crawlOwnershipInvalid + ` BEGIN SELECT RAISE(ABORT, \'incomplete crawl ownership\'); END;`\nconst crawlOwnershipUpdateGuard = `CREATE TRIGGER IF NOT EXISTS ex_crawl_owner_update BEFORE UPDATE OF crawl_project_id,crawl_task_id,crawl_session_id,crawl_account_tag,crawl_role_tag,crawl_proxy_port,crawl_target_origin ON exchanges WHEN ` + crawlOwnershipInvalid + ` BEGIN SELECT RAISE(ABORT, \'incomplete crawl ownership\'); END;`\n\n// ensureCrawlOwnershipSchema runs after indexSchema on the same pinned\n// connection. The additive migration is atomic and repeatable; it never\n// rewrites existing captures or infers ownership from their headers.\nfunc ensureCrawlOwnershipSchema(ctx context.Context, conn *sql.Conn) error {\n\ttx, err := conn.BeginTx(ctx, nil)\n\tif err != nil {\n\t\treturn err\n\t}\n\tdefer tx.Rollback()\n\trows, err := tx.QueryContext(ctx, `PRAGMA table_info(exchanges)`)\n\tif err != nil {\n\t\treturn err\n\t}\n\texisting := map[string]string{}\n\tfor rows.Next() {\n\t\tvar cid, notnull, pk int\n\t\tvar name, kind string\n\t\tvar dflt any\n\t\tif err := rows.Scan(&cid, &name, &kind, &notnull, &dflt, &pk); err != nil {\n\t\t\trows.Close()\n\t\t\treturn err\n\t\t}\n\t\texisting[name] = kind\n\t}\n\trows.Close()\n\tif err := rows.Err(); err != nil {\n\t\treturn err\n\t}\n\tif existing["id"] != "TEXT" {\n\t\treturn fmt.Errorf("unexpected exchanges schema")\n\t}\n\tfor _, col := range crawlOwnershipColumns {\n\t\tif typ, ok := existing[col.name]; ok {\n\t\t\twant := "TEXT"\n\t\t\tif col.name == "crawl_proxy_port" {\n\t\t\t\twant = "INTEGER"\n\t\t\t}\n\t\t\tif typ != want {\n\t\t\t\treturn fmt.Errorf("unexpected type for %s: %s", col.name, typ)\n\t\t\t}\n\t\t\tcontinue\n\t\t}\n\t\tif _, err := tx.ExecContext(ctx, col.ddl); err != nil {\n\t\t\treturn fmt.Errorf("add %s: %w", col.name, err)\n\t\t}\n\t}\n\tfor _, ddl := range []string{crawlOwnershipIndexes, crawlOwnershipInsertGuard, crawlOwnershipUpdateGuard} {\n\t\tif _, err := tx.ExecContext(ctx, ddl); err != nil {\n\t\t\treturn fmt.Errorf("crawl ownership schema: %w", err)\n\t\t}\n\t}\n\treturn tx.Commit()\n}\n'
TEST = 'package traffic\n\nimport (\n\t"context"\n\t"database/sql"\n\t"path/filepath"\n\t"testing"\n)\n\nfunc TestCrawlOwnershipSchemaV63(t *testing.T) {\n\tctx := context.Background()\n\tstore, err := sql.Open("sqlite", filepath.Join(t.TempDir(), "index.sqlite"))\n\tif err != nil {\n\t\tt.Fatal(err)\n\t}\n\tdefer store.Close()\n\tconn, err := store.Conn(ctx)\n\tif err != nil {\n\t\tt.Fatal(err)\n\t}\n\tdefer conn.Close()\n\texec := func(q string, args ...any) {\n\t\tt.Helper()\n\t\tif _, err := conn.ExecContext(ctx, q, args...); err != nil {\n\t\t\tt.Fatal(err)\n\t\t}\n\t}\n\tcount := func(q string, args ...any) int {\n\t\tt.Helper()\n\t\tvar n int\n\t\tif err := conn.QueryRowContext(ctx, q, args...).Scan(&n); err != nil {\n\t\t\tt.Fatal(err)\n\t\t}\n\t\treturn n\n\t}\n\texec(indexSchema)\n\texec(`INSERT INTO exchanges(id,ts,host,url) VALUES(\'legacy\',1,\'lab\',\'http://lab/\')`)\n\texec(`INSERT INTO exchange_bodies(id,req_head,resp_head) VALUES(\'legacy\',\'original request\',\'original response\')`)\n\tfor i := 0; i < 2; i++ {\n\t\tif err := ensureCrawlOwnershipSchema(ctx, conn); err != nil {\n\t\t\tt.Fatal(err)\n\t\t}\n\t}\n\tif count(`SELECT count(*) FROM exchanges WHERE id=\'legacy\' AND crawl_session_id IS NULL`) != 1 {\n\t\tt.Fatal("legacy ownership changed")\n\t}\n\tif count(`SELECT count(*) FROM exchange_bodies WHERE id=\'legacy\' AND req_head=\'original request\' AND resp_head=\'original response\'`) != 1 {\n\t\tt.Fatal("legacy bodies changed")\n\t}\n\tif count(`SELECT count(*) FROM sqlite_master WHERE type=\'index\' AND name IN (\'idx_ex_crawl_session_ts\',\'idx_ex_crawl_task_session\',\'idx_ex_crawl_project_ts\')`) != 3 {\n\t\tt.Fatal("missing indexes")\n\t}\n\texec(`INSERT INTO exchanges(id,ts,host) VALUES(\'standard\',2,\'lab\')`)\n\tif _, err := conn.ExecContext(ctx, `INSERT INTO exchanges(id,crawl_session_id) VALUES(\'partial\',\'s1\')`); err == nil {\n\t\tt.Fatal("partial ownership accepted")\n\t}\n\tif _, err := conn.ExecContext(ctx, `UPDATE exchanges SET crawl_task_id=\'13\' WHERE id=\'legacy\'`); err == nil {\n\t\tt.Fatal("partial update accepted")\n\t}\n\tconst insert = `INSERT INTO exchanges(id,ts,host,crawl_project_id,crawl_task_id,crawl_session_id,crawl_account_tag,crawl_role_tag,crawl_proxy_port,crawl_target_origin) VALUES(?,?,?,?,?,?,?,?,?,?)`\n\texec(insert, "a", 3, "lab", "p1", "13", "s1", "alice", "user", 8093, "http://lab:5101")\n\texec(insert, "b", 4, "lab", "p1", "14", "s2", "admin", "admin", 8094, "http://lab:5101")\n\tif count(`SELECT count(*) FROM exchanges WHERE crawl_task_id=? AND crawl_session_id=?`, "13", "s1") != 1 {\n\t\tt.Fatal("scope query returned wrong count")\n\t}\n\tif count(`SELECT count(*) FROM exchanges WHERE crawl_task_id=? AND crawl_session_id=? AND id=\'b\'`, "13", "s1") != 0 {\n\t\tt.Fatal("cross-session query returned row")\n\t}\n\tif _, err := conn.ExecContext(ctx, insert, "bad", 5, "lab", "p1", "13", "s1", "alice", "user", 0, "http://lab:5101"); err == nil {\n\t\tt.Fatal("invalid port accepted")\n\t}\n\t// Old capture paths still omit the new columns; they must remain unowned.\n\texec(`INSERT OR REPLACE INTO exchanges(id,ts,host) VALUES(\'a\',6,\'lab\')`)\n\tif count(`SELECT count(*) FROM exchanges WHERE id=\'a\' AND crawl_session_id IS NULL`) != 1 {\n\t\tt.Fatal("replacement inherited previous ownership")\n\t}\n\tt.Log("PASS: repeatable migration, legacy preservation, complete ownership shape and scoped SQL")\n}\n'

ANCHOR = '\tif _, err := conn.ExecContext(ctx, indexSchema); err != nil {\n\t\treturn err\n\t}\n'
CALL = '\tif err := ensureCrawlOwnershipSchema(ctx, conn); err != nil {\n\t\treturn fmt.Errorf("crawl ownership migration: %w", err)\n\t}\n'

def sql_selftest(src):
    # Execute the exact DDL embedded in the generated Go source, only in memory.
    base = re.search(r'const indexSchema = `([^`]+)`', src).group(1)
    columns = re.findall(r'`(ALTER TABLE exchanges ADD COLUMN [^`]+)`', GO)
    indexes = re.search(r'const crawlOwnershipIndexes = `([^`]+)`', GO).group(1)
    invalid = re.search(r'const crawlOwnershipInvalid = `([^`]+)`', GO).group(1)
    guards = [a + invalid + b for a,b in re.findall(r'const crawlOwnership(?:Insert|Update)Guard = `([^`]+)` \+ crawlOwnershipInvalid \+ `([^`]+)`',GO)]
    assert len(columns)==7 and len(guards)==2
    with sqlite3.connect(':memory:') as db:
        db.executescript(base)
        db.execute("INSERT INTO exchanges(id,ts,host) VALUES('old',1,'lab')")
        db.execute("INSERT INTO exchange_bodies(id,req_head,resp_head) VALUES('old','request','response')")
        for _ in range(2):
            existing = {r[1] for r in db.execute('PRAGMA table_info(exchanges)')}
            for ddl in columns:
                if ddl.split()[5] not in existing: db.execute(ddl)
            db.executescript(indexes)
            for ddl in guards: db.execute(ddl)
        assert db.execute("SELECT crawl_session_id FROM exchanges WHERE id='old'").fetchone()==(None,)
        assert db.execute("SELECT req_head,resp_head FROM exchange_bodies WHERE id='old'").fetchone()==('request','response')
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name IN ('idx_ex_crawl_session_ts','idx_ex_crawl_task_session','idx_ex_crawl_project_ts')").fetchone()==(3,)
        for bad in ("INSERT INTO exchanges(id,crawl_session_id) VALUES('partial','s1')", "UPDATE exchanges SET crawl_task_id='13' WHERE id='old'"):
            try: db.execute(bad)
            except sqlite3.IntegrityError: pass
            else: raise AssertionError('partial ownership accepted')
        insert='INSERT INTO exchanges(id,ts,host,crawl_project_id,crawl_task_id,crawl_session_id,crawl_account_tag,crawl_role_tag,crawl_proxy_port,crawl_target_origin) VALUES(?,?,?,?,?,?,?,?,?,?)'
        db.execute(insert,('a',3,'lab','p1','13','s1','alice','user',8093,'http://lab:5101'))
        db.execute(insert,('b',4,'lab','p1','14','s2','admin','admin',8094,'http://lab:5101'))
        assert db.execute('SELECT id FROM exchanges WHERE crawl_task_id=? AND crawl_session_id=?',('13','s1')).fetchall()==[('a',)]
        db.execute("INSERT OR REPLACE INTO exchanges(id,ts,host) VALUES('a',6,'lab')")
        assert db.execute("SELECT crawl_session_id FROM exchanges WHERE id='a'").fetchone()==(None,)
    print('PASS: in-memory SQLite DDL, legacy rows/bodies, indexes, repeatability, partial identity rejection and scoped SQL')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    root=Path.cwd()
    src=root/'traffic/traffic.go'
    new=root/'traffic/crawl_ownership_schema.go'
    test=root/'traffic/crawl_ownership_schema_test.go'
    if not (root/'go.mod').is_file() or not src.is_file(): raise SystemExit('Run from ARTEX repository root')
    raw=src.read_bytes()
    original=raw.decode().replace('\r\n','\n')
    if original.count(ANCHOR)!=1 or CALL in original or new.exists() or test.exists():
        raise SystemExit('STOP: anchor mismatch or patch already applied; no files changed')
    if 'func (t *Traffic) initIndex() error {' not in original: raise SystemExit('STOP: unexpected initIndex')
    sql_selftest(original)
    if args.check:
        print('PASS: all anchors matched; no files changed')
        return
    backup=Path.home()/'artex-v6-backup'/('v632-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup.mkdir(parents=True,exist_ok=False)
    shutil.copy2(src,backup/'traffic.go')
    updated=original.replace(ANCHOR,ANCHOR+CALL,1)
    if b'\r\n' in raw: updated=updated.replace('\n','\r\n')
    created=[]
    try:
        for path,content in [(new,GO),(test,TEST)]:
            with path.open('x',encoding='utf-8') as f:
                created.append(path)
                f.write(content)
        src.write_bytes(updated.encode())
    except Exception:
        shutil.copy2(backup/'traffic.go',src)
        for path in created: path.unlink(missing_ok=True)
        raise
    print('PASS: V6.3.2 schema source patch applied (no runtime database touched)')
    print('Backup:',backup)
    for p in (src,new,test): print('Modified:',p.relative_to(root))

if __name__=='__main__': main()
