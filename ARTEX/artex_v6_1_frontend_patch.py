#!/usr/bin/env python3
"""Patch the V5.2 CreateTaskSheet to add a managed-crawling UI. Run from ARTEX root."""
from pathlib import Path
from datetime import datetime
import shutil
import sys

p = Path('web/src/app/(main)/function/tasks/page.tsx')
a = Path('web/src/lib/api.ts')
if not p.is_file() or not a.is_file():
    sys.exit('STOP: Run from the ARTEX repository root.')
api = a.read_text(encoding='utf-8')
if 'crawlSessionId?: string;' not in api or 'crawl_session_id: input.crawlSessionId || undefined,' not in api:
    sys.exit('STOP: Frontend API crawlSessionId patch is missing.')
raw = p.read_bytes()
s = raw.decode('utf-8').replace('\r\n', '\n')
start = s.index('function CreateTaskSheet({')
end = s.index('\n}\n', start) + 2
c = s[start:end]
if 'V6_MANAGED_CRAWLING_UI' in c:
    sys.exit('SKIP: V6.1 managed crawling UI is already present.')

def replace(old, new):
    global c
    if c.count(old) != 1:
        sys.exit('STOP: Expected exactly one matching anchor: ' + repr(old[:120]))
    c = c.replace(old, new, 1)

replace('  const [open, setOpen] = React.useState(false);', '''  // V6_MANAGED_CRAWLING_UI: registered-session workflow; no automatic proxy allocation yet.
  type CrawlAccount = {
    session: string;
    project: string;
    account: string;
    role: string;
    port: number;
    password: string;
  };
  type CrawlResult = { account: string; taskId: string | null };
  const [crawlMode, setCrawlMode] = React.useState(false);
  const [crawlAccounts, setCrawlAccounts] = React.useState<CrawlAccount[]>([]);
  const [crawlResults, setCrawlResults] = React.useState<CrawlResult[]>([]);
  const [crawlConfirmed, setCrawlConfirmed] = React.useState(false);
  const [crawlLoading, setCrawlLoading] = React.useState(false);
  const crawlSubmitting = React.useRef(false);
  const crawlTarget = "http://host.docker.internal:5000";
  const [open, setOpen] = React.useState(false);''')

replace('  async function createTask() {', '''  function resetCrawlForm() {
    setCrawlAccounts([]);
    setCrawlResults([]);
    setCrawlConfirmed(false);
  }

  function handleSheetOpenChange(next: boolean) {
    if (!next && (creating || crawlLoading || crawlSubmitting.current)) return;
    if (!next) {
      resetCrawlForm();
      setCrawlMode(false);
    }
    setOpen(next);
  }

  async function loadCrawlManifest(file: File | undefined) {
    if (!file || creating || crawlSubmitting.current || crawlResults.length > 0) return;
    resetCrawlForm();
    setCrawlLoading(true);
    try {
      if (file.size > 128 * 1024) throw new Error("Manifest too large");
      const parsed: unknown = JSON.parse(await file.text());
      if (!Array.isArray(parsed) || parsed.length < 1 || parsed.length > 2) {
        throw new Error("Select a manifest with one or two registered sessions");
      }
      const ident = /^[A-Za-z0-9_-]{1,128}$/;
      const rows: CrawlAccount[] = parsed.map((entry: unknown) => {
        if (typeof entry !== "object" || entry === null) throw new Error("Invalid session");
        const row = entry as Record<string, unknown>;
        const session = row.session_id;
        const project = row.project_id;
        const account = row.account_tag;
        const role = row.role_tag;
        const port = row.proxy_port;
        if (typeof session !== "string" || !ident.test(session) ||
            typeof project !== "string" || !ident.test(project) ||
            typeof account !== "string" || !ident.test(account) ||
            (role !== "admin" && role !== "user") ||
            typeof port !== "number" || !Number.isInteger(port) || port < 8081 || port > 8180 ||
            row.proxy_url !== `http://host.docker.internal:${port}` ||
            (row.target_url !== crawlTarget && row.target_url !== `${crawlTarget}/`)) {
          throw new Error("Invalid session or target unsupported by V5.2");
        }
        return { session, project, account, role, port, password: "" };
      });
      if (new Set(rows.map((r) => r.session)).size !== rows.length ||
          new Set(rows.map((r) => r.port)).size !== rows.length ||
          new Set(rows.map((r) => r.account)).size !== rows.length ||
          new Set(rows.map((r) => r.project)).size !== 1) {
        throw new Error("Duplicate sessions, ports, accounts or mixed projects");
      }
      setCrawlAccounts(rows);
      toast.success("Session manifest loaded. Enter the matching test passwords.");
    } catch {
      toast.error("Invalid manifest. Use the registered Lab V2 batch (1–2 accounts).");
    } finally {
      setCrawlLoading(false);
    }
  }

  async function createManagedCrawlTasks() {
    if (crawlSubmitting.current || creating || crawlLoading || crawlResults.length > 0) return;
    if (!crawlConfirmed || !crawlAccounts.length || crawlAccounts.some((r) => !r.password)) {
      toast.error("Confirm scope and registered sessions, and enter all test passwords.");
      return;
    }
    crawlSubmitting.current = true;
    setCreating(true);
    try {
      const rows = crawlAccounts;
      const outcomes = await Promise.allSettled(rows.map((row) => api.createTask({
        name: `V6-CRAWL-${row.account}-${row.role}`,
        categoryId: categoryID,
        description: `Authorized Lab V2 API discovery for ${row.account} (${row.role}). Use the assigned managed proxy and browser session.`,
        goal: `Perform authorized authenticated API discovery at ${crawlTarget}. Use only the assigned test account, Playwright browser session and ARTEX_CRAWL_PROXY. Log in normally and verify the authenticated account and role. Explore accessible UI menus, pages, tabs and read-only functions. Observe actual HTTP requests and deduplicate API endpoints by method and path. Do not guess endpoints, bypass access controls, exploit vulnerabilities, register accounts or perform destructive actions. Record observed API evidence using the ARTEX tools. Review unvisited safe UI elements before finishing. Close only the assigned browser session and summarize coverage limitations.`,
        llmProfileIds: llmProfileIDs.map(Number),
        llmRotate,
        seedFirstIntent: false,
        coverageEnabled: true,
        crawlSessionId: row.session,
        credentials: [{ domain: new URL(crawlTarget).hostname, username: row.account, password: row.password, note: `Authorized Lab V2 ${row.role} account` }],
      })));
      const results: CrawlResult[] = outcomes.map((outcome, i) => ({
        account: rows[i].account,
        taskId: outcome.status === "fulfilled" ? String(outcome.value.id) : null,
      }));
      setCrawlResults(results);
      const count = results.filter((r) => r.taskId !== null).length;
      if (count === rows.length) toast.success(`${count}/${rows.length} crawling tasks created`);
      else toast.error(`${count}/${rows.length} creation requests confirmed. Check the task list before retrying.`);
      onCreated();
    } catch {
      // A request failure may occur after server-side creation. Never retry automatically.
      setCrawlResults(crawlAccounts.map((row) => ({ account: row.account, taskId: null })));
      toast.error("Creation could not be confirmed. Check the task list before retrying.");
    } finally {
      setCrawlAccounts((rows) => rows.map((row) => ({ ...row, password: "" })));
      setCrawlConfirmed(false);
      setCreating(false);
      crawlSubmitting.current = false;
    }
  }

  async function createTask() {''')

replace('<Sheet open={open} onOpenChange={setOpen}>', '<Sheet open={open} onOpenChange={handleSheetOpenChange}>')
replace('''          <div className="grid gap-5">
            <TaskTemplateControls''', '''          <div className="grid gap-5">
            <div className="grid gap-2">
              <Label>Task mode</Label>
              <div className="flex flex-wrap gap-2">
                <Button type="button" variant={crawlMode ? "outline" : "default"}
                  disabled={creating || uploading || crawlLoading || crawlResults.length > 0}
                  onClick={() => { resetCrawlForm(); setCrawlMode(false); }}>
                  Standard task
                </Button>
                <Button type="button" variant={crawlMode ? "default" : "outline"}
                  disabled={creating || uploading || crawlLoading || crawlResults.length > 0}
                  onClick={() => setCrawlMode(true)}>
                  API Crawling
                </Button>
              </div>
            </div>
            {crawlMode ? (
              <div className="grid gap-5">
                <div className="grid gap-2">
                  <Label htmlFor="crawl-target">Target URL</Label>
                  <Input id="crawl-target" value={crawlTarget} readOnly />
                  <p className="text-muted-foreground text-xs">V6.1 uses the existing Lab V2 backend. Other targets and HTTPS are not enabled yet.</p>
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="crawl-manifest">Registered session manifest (sessions.json)</Label>
                  <Input id="crawl-manifest" type="file" accept=".json,application/json"
                    disabled={creating || crawlLoading || crawlResults.length > 0}
                    onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; void loadCrawlManifest(file); }} />
                  <p className="text-muted-foreground text-xs">Import the current, already registered batch. The file is read locally in this browser; only required task fields are submitted. Keep the proxy manager running.</p>
                </div>
                {crawlAccounts.map((row, i) => (
                  <div key={row.session} className="grid gap-2 rounded-lg border p-3">
                    <div className="font-medium">Account {i + 1} · {row.account} ({row.role})</div>
                    <p className="text-muted-foreground break-all text-xs">Project: {row.project} · Proxy: {row.port} · Session: {row.session}</p>
                    <Label htmlFor={`crawl-password-${row.session}`}>Test password</Label>
                    <Input id={`crawl-password-${row.session}`} type="password" autoComplete="new-password"
                      value={row.password} disabled={creating || crawlResults.length > 0}
                      onChange={(e) => setCrawlAccounts((prev) => prev.map((item) => item.session === row.session ? { ...item, password: e.target.value } : item))} />
                  </div>
                ))}
                <Field>
                  <FieldLabel htmlFor="crawl-llm-profiles">LLM config chain</FieldLabel>
                  <TaskLLMProfileChain profiles={profiles} value={llmProfileIDs} rotate={llmRotate}
                    onRotateChange={setLLMRotate} onValueChange={setLLMProfileIDs}
                    inputId="crawl-llm-profiles" portalContainer={sheetContentRef} />
                </Field>
                <p className="text-muted-foreground text-xs">One task per account. Execution uses the existing ARTEX task concurrency settings. Credentials are sent to the configured LLM provider; use dedicated lab accounts only.</p>
                <label className="flex items-start gap-2 text-sm">
                  <Checkbox checked={crawlConfirmed} disabled={creating || crawlResults.length > 0}
                    onCheckedChange={(v) => setCrawlConfirmed(!!v)} />
                  I am authorized to crawl this lab and have verified that these fresh registered sessions match the test accounts.
                </label>
                {crawlResults.length > 0 && (
                  <div className="grid gap-2 rounded-lg border p-3" role="status">
                    <div className="font-medium">Creation results (not completion status)</div>
                    {crawlResults.map((result) => (
                      <div key={result.account} className="text-sm">{result.account}: {result.taskId === null ? "Not confirmed — check task list" : `Task #${result.taskId} created`}</div>
                    ))}
                    <p className="text-muted-foreground text-xs">Check Tasks for execution progress. Do not retry this batch automatically; registered sessions are single-use. Close and import a fresh batch for another run.</p>
                  </div>
                )}
              </div>
            ) : (
            <>
            <TaskTemplateControls''')
replace('''            </Collapsible>
          </div>
        </div>

        <SheetFooter''', '''            </Collapsible>
            </>
            )}
          </div>
        </div>

        <SheetFooter''')
replace('''            <Button variant="outline">{t("Cancel")}</Button>''', '''            <Button variant="outline" disabled={creating || crawlLoading}>{crawlMode && crawlResults.length > 0 ? "Close" : t("Cancel")}</Button>''')
replace('''          <Button onClick={createTask} disabled={creating || uploading}>
            {creating && <Spinner data-icon="inline-start" />}
            {creating ? t("Creating") : t("Create")}
          </Button>''', '''          <Button onClick={crawlMode ? createManagedCrawlTasks : createTask}
            disabled={creating || uploading || crawlLoading || (crawlMode && (!crawlConfirmed || !crawlAccounts.length || crawlAccounts.some((row) => !row.password) || crawlResults.length > 0))}>
            {creating && <Spinner data-icon="inline-start" />}
            {creating ? t("Creating") : crawlMode ? "Create crawling tasks" : t("Create")}
          </Button>''')

out = s[:start] + c + s[end:]
if b'\r\n' in raw and raw.count(b'\r\n') == raw.count(b'\n'):
    out = out.replace('\n', '\r\n')
if '--check' in sys.argv:
    print('PASS: All patch anchors matched; no files changed.')
    sys.exit(0)
backup = Path.home() / 'artex-v6-backup' / ('tasks-page-before-v61-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.tsx')
backup.parent.mkdir(parents=True, exist_ok=True)
shutil.copy2(p, backup)
p.write_bytes(out.encode('utf-8'))
print('PASS: V6.1 managed crawling UI added.')
print('Backup:', backup)
print('Modified:', p)
