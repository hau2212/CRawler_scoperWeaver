# api-recon (UI API crawler v3.1.4) — reference

## A. Valid form data

The goal is to pass client-side validation so the real API call fires. Use
plain, ordinary values. Put the run marker in every free-text field.

| Field looks like | Value |
|---|---|
| name, title, subject, comment, description, message | `SWTEST-<RUN_ID> <field>` |
| email | `swtest+<RUN_ID>@example.com` (never the ACCOUNT email unless it is a login form) |
| phone / mobile | `0901234567` (adapt to the country format shown) |
| ZIP / postal code | `70000` |
| address / street | `SWTEST-<RUN_ID> 1 Test Street` |
| city / country / state | `Ho Chi Minh City` / `Vietnam` / first option |
| date | today, or the first allowed date (respect min/max) |
| number / quantity / amount | the minimum allowed, else `1` |
| card number (test) | `4111111111111111`, expiry a future month/year, CVC `123` |
| password (new) | only in a registration form you were told to use: `Swtest!<RUN_ID>9` |
| URL | `https://example.com/swtest` |
| file upload | a tiny file you create: `printf 'swtest' > <OUT>/tmp/swtest.txt` (PDF/image if the field requires it) |
| rating / slider | a middle value |
| select / radio | the first option that is not a placeholder |
| terms / consent checkbox | checked |

A field with an error message after submit: read the message, correct that
field once, then `retry`.

## B. Ledger commands

All commands: `python3 <OUT>/cs.py --out <OUT> <command> …`

| Command | When | Output |
|---|---|---|
| `init …` | once per role run (§2 of SKILL.md) | `OK init …` |
| `run [--seconds 270] [--max 400] [--verbose] [--no-recon]` | the loop (§3 of SKILL.md): the engine executes actions until its time/action budget, DONE, a lost session it cannot restore, or HELP before the terminal phase | `RECON …`, `RUN A… -> …` (actions with news), `RUN SUMMARY …`, then `RUN PAUSED` / `RUN HELP n …` / `RUN STOPPED NEED_LOGIN …` / `RUN DONE …` |
| `help [--list] [--waive]` | `RUN HELP`, or any time HELP items wait | `HELP <A> (<n> more) why: …` + the output of `step`; `GOAL <A>: …` for an API target; `NO_HELP` when empty |
| `recon` | manual: read API targets and SPA routes from the client-side JS again (`run` does it by itself) | `RECON scripts=… api_targets=… routes_queued=…` |
| `release` | last ledger command of an intent that ends before the crawl is done | `OK released` (the next worker continues at once) |
| `harvest [--action A]` | after every action; without `--action` once at setup | `RESULT`, `INFO`, `APIS`, call lines, `SESSION`, `SNAPSHOT` |
| `next [--at S]` | start of every step | JSON (`cmd` = `ACT` or `DONE`) |
| `restore --to S --action A` | when `at_ok` is false | `MATCH` / `MATCH_BY_ELEMENT` / `MISMATCH` / `SESSION_LOST` |
| `locate --action A --snapshot F` | before executing | `REF eN [DISABLED]` / `NOTFOUND … closest=[…]` |
| `inputs --snapshot F` | before filling a form | `ref<TAB>role<TAB>name[<TAB>[flags]]` per field |
| `need A --needs r1,r2 [--evidence T]` | data missing | `SUBGOAL …` / `WAIT_…` / `READY` |
| `produce --resource R --by A` | data was created | `OK R=n [WOKE …]` |
| `consume --resource R` | data was used up | `OK R=n` |
| `retry A --reason R [--detail T]` | transient failure, try again now | `RETRY …` / `FAILED …` (after max retries, logged) |
| `defer A --evidence T` | unusable, cause unknown | parked for the final pass |
| `mark A --status hidden_by_role|done` | role restriction / manual completion | `OK` |
| `fail A --reason R [--detail T] [--screenshot P] [--evidence T]` | give up on A now | logged |
| `terminal A [--detail T]` | A would end the session | moved to the terminal queue |
| `guard on|off|status` | `on` once at setup (and after re-opening the browser) | `GUARD VERIFIED` / `GUARD UNVERIFIED …` |
| `owncheck --action A [--pick]` | before every edit/delete action | `OWNED REF eN via marker|id …` / `NOT_OWNED …` / `NOTFOUND` |
| `owned [--last N]` | see what the run created | one line per record |
| `modify A` | A edits an existing record but was not classified so | moved to the late phase |
| `session --event lost|restored|relogin_failed [--action A]` | session events | instructions |
| `relogin` | after a lost session | `RESTORED` / `NEED_LOGIN` |
| `auto [--max 25]` | start of every loop round: runs plain clicks/links itself | `AUTO A… -> RESULT …` lines, then `HANDOFF <A> …` / harvest output + `AUTO stopped` / `AUTO paused` |
| `step` | a manual loop turn (replaces next + restore + locate) | `NEXT {json}`, `RESTORE …` / `DIRECT …`, `LOCATE REF eN` / `LOCATE NOTFOUND …` |
| `overlay` | a dialog covers the page / click intercepted | `OVERLAY closed: <button>` / `NO_OVERLAY` |
| `authcheck --snapshot F --url U` | doubt about the session | `AUTHED` / `NOT_AUTHED` |
| `static --file F` | import a static endpoint list (`METHOD /path` per line, e.g. from an OpenAPI document) | `OK static endpoints added=n` |
| `status` | every ~25 actions | one line of counters |
| `report` | at the end | files written (incl. `api_list.xlsx`) |
| `score --truth F` | after report, if a ground-truth list exists | coverage table, `score.md` |
| `observe --url U --snapshot F [--from A] [--check S]` | manual fallback when `harvest` cannot run | as `RESULT` |
| `api --file F [--action A]` | manual fallback: record a saved `requests` output | `NEW …` lines |
| `flow start|end [--name N] [--action A]` | rare: force a flow when the ledger did not detect one | `OK` |
| `managed` | ARTEX managed crawl: first command of every intent (SKILL.md §1.1) | `MANAGED … proxy_auth=… account=… role=… target=… project=… write_policy=… methods=… write_allow=…`, `RUN_ID=…`, `OUT=…`, `PEER …` lines, then `FRESH`/`RESUME`; or `NOT_MANAGED`, or `ERROR` |
| `pw [--session SES] -- <args>` | every browser command (`PW`); in a managed crawl the session comes from `ARTEX_CRAWL_SESSION` | playwright-cli output |

Screenshots for evidence: `PW screenshot --filename=<OUT>/shots/<A>.png`, then
pass `--screenshot shots/<A>.png` to `fail`.

## C. Failure reasons (`failed_flows.jsonl`)

| reason | category | Use when |
|---|---|---|
| `validation_failed` | failed | form rejected after a corrected retry |
| `restore_failed` | failed | the browser cannot be brought back to the screen (and the action is not a plain link with `direct`) |
| `no_verdict` | failed | (ledger) the action was handed out but never closed; closed automatically by the next `next` |
| `no_request` | failed | the control was clicked but sent nothing, after retries |
| `anon_login_skipped` | skipped | (ledger) a login submit during the logged-out sweep: the run never logs in again |
| `login_form_skipped` | skipped | (engine) a login form met during the crawl: never submitted with other data, so the browser cannot switch to another account |
| `needs_agent` | failed | (engine) a HELP item nobody handled (or the HELP list was full / waived) |
| `goal_not_reached` | failed | an API target from the client-side code that no UI action sent |
| `element_not_found` | failed | ordinary control vanished (after retries) |
| `session_lost` | failed | relogin failed |
| `server_error` | failed | 5xx made the flow impossible |
| `timeout` | failed | page or request never finished |
| `unmet_precondition` | failed | (ledger) still missing data after the final pass |
| `inactive_unknown` | failed | (ledger) control never became usable, cause unknown |
| `dependency_cycle` | failed | A needs B and B needs A |
| `unexpected_navigation` | failed | flow jumped somewhere it cannot continue from |
| `blocked_system` | skipped | whole-application wipe skipped because of `init --block-system-reset` (default: it runs at the very end) |
| `blocked_captcha`, `blocked_mfa` | blocked | human verification required |
| `skipped_session_terminating` | skipped | (ledger) deferred to the terminal phase |
| `terminal_not_allowed` | skipped | (ledger) password change disabled / account deletion |
| `skipped_destructive` | skipped | edit/delete control while `--destructive skip` (or after a violation) |
| `skipped_not_owned` | skipped | target not created by this run (also written automatically for every write the guard blocked) |
| `skipped_bulk` | skipped | (ledger) bulk delete/update control, never executed |
| `skipped_write_policy` | skipped | managed crawl with `write_policy=read_only`: the write was clicked once, the tagging proxy answered 403, nothing reached the server |
| `ownership_violation` | violation | (ledger) a write reached data this run did not create; all further edits/deletes disabled |
| `out_of_scope` | skipped | (ledger) navigation left the scope and was undone |
| `budget_exhausted`, `max_depth` | skipped | (ledger) limits reached |
| `hidden_by_role` | finding | not an error: input for authorization tests |

"skipped" is policy working as intended; "finding" is useful output; "violation" must be zero.

## D. Output files (in `<OUT>`)

| File | Content |
|---|---|
| `state.json` | the ledger (screens, actions, queues, resources, endpoints) |
| `api_capture.jsonl` | every in-scope request seen, with the action and screen that caused it |
| `api_list.txt` / `api_list.xlsx` | one line per endpoint: `METHOD /path/{id}?params  statuses  source  count  params=…` (the xlsx adds hidden form inputs, first screen and a sample URL). Source `runtime` = captured; `runtime-hidden-route` = captured on a page that no UI link leads to (an SPA route read from the client JS, opened directly); `blocked-not-executed` = only seen as a write the guard stopped; `ui-link-not-captured` = an in-scope link seen on a screen whose GET was never captured, e.g. logout or a screen that could not be restored; `form-not-submitted` = a `<form>` seen on a screen, never submitted, listed with its parameter names) |
| `score.md` | only after `CS score --truth <file>`: captured / seen / missing per ground-truth endpoint |
| `req/*.txt` | full request/response of each endpoint's first occurrence |
| `owned_resources.json` | records created by this run: noun, id, creating endpoint, action, deleted flag |
| `bodies/` | request/response bodies of write calls (used to find created ids) |
| `tmp/guard.js` | the guard currently installed in the browser |
| `failed_flows.jsonl` | every failed / blocked / skipped / finding row (schema below) |
| `failed_summary.md` | the same, grouped by category and reason |
| `summary.md` | run overview: phases, endpoints by method, status counts, flows |
| `events.jsonl` | flow start/end, subgoals, produce/consume, session events, phases, recon, residual goals |
| `recon.json` | what recon read from the client-side JavaScript: API-looking paths (with the HTTP method when the code shows it) and SPA routes |
| `auth.json.session.json` | the tab's sessionStorage saved with `auth.json` (0600); `relogin` restores it |
| `hidden_by_role.json` | lower roles only: views, controls and APIs the reference role had |
| `snaps/` | snapshots (`current.yaml` = latest) |

`failed_flows.jsonl` row:

```json
{"ts":"…","run_id":"jshop-01","role":"customer","action":"A112","state":"S12",
 "url":"http://…/#/payment/shop","flow":"checkout","depth":6,"label":"button:Continue",
 "click_path":["button:Your Basket #","button:Checkout","button:Continue"],
 "reason":"unmet_precondition","category":"failed","detail":"…",
 "needs":["payment_card"],"retries":2,"evidence":"…","screenshot":"shots/A112.png"}
```

## E. How the ledger crawls (for reasoning, not for manual work)

- **Engine (v3, `run`)**: executes every handed-out action itself. Links and buttons: click
  (a click that times out is retried after closing what is open and replaying the way to the
  screen). Forms: every enabled field next to the control (same dialog or main area) gets a
  valid value from its name (email, password, card, month/year, phone, zip, quantity, date,
  url, username, free text with the run marker `SWTEST-<run>-n`); comboboxes take a
  non-placeholder option (native `<select>` or the option list a click opens); checkboxes and
  switches are checked, one radio is picked; file pickers get the test PNG/PDF; arithmetic
  CAPTCHAs are answered when `--lab-captcha allow`. A form that sends no write call and shows
  a validation message is filled again with other values once. Confirm dialogs are accepted
  for edit/delete/terminal actions and dismissed otherwise. A 2xx POST/PUT/PATCH records the
  created resource (`produce`) and wakes the actions waiting for it. A screen that shows the
  run marker displays data a form created: its controls get a bonus.
- **Icon-only controls (v3.1)**: the accessibility snapshot gives an icon button (trash, pencil,
  paper plane, "x", a hidden material ligature) no name. Right after each snapshot one `eval`
  reads the DOM evidence of every unnamed control (matched by its box): inline handler
  (`onclick="deleteComment(5)"`), test id, tooltip / `aria-describedby`, icon class (`fa-trash`,
  `lucide-pencil`, `data-icon`, `<use href>`, ligature text), own id/class, a text field right
  next to it. It becomes a stable name such as `delete attachment [icon]`, `edit comment [icon]`,
  `send comment [icon]`, `close [×]`, or `icon comment (b) [icon]` (context + position) when
  nothing names the function. The names live in `<snapshot>.hints.json`; `kind`, siblings,
  de-dup and `locate` use them like real names (`[icon]` marks them in reports). An icon next to
  a text area is a form submit (the field gets filled first); an "x" on a list row removes it.
  An icon whose function the DOM does not tell and that opens a confirm dialog during the crawl:
  the dialog text decides ("Delete this file?" -> dismissed now, run with the deletes of the late
  phase; account deletion / logout wording -> terminal rules; anything else is accepted).
- **Before the terminal phase (v3.1.1)**: deletes or screens registered after the late phase (HELP
  work, a screen opened late) are not left behind: if the late list, the queue or the retry list
  still holds work, the engine goes back once (crawl -> final pass -> late) before the terminal
  actions. In the late phase an edit of the same screen that has not run yet goes before its
  delete. An edit/delete/icon control whose row is gone (deleted earlier, a reset, another role)
  makes the engine run the form that created that kind of data again (same screen type, the
  producer of the matching resource first) and then retry the control, once per action, at most
  12 times per run.
- **v3.1.2**: a `prompt()` dialog is answered with a value (field rules on its message, else
  `SWTEST-<run> edited`): accepting it empty gives the app "" and an edit-by-prompt sends nothing.
  Late-phase order: edits, then the delete icons of rows inside a page (comments, attachments),
  then the page's own Delete (it takes the page and its rows with it), bulk last. Controls,
  dialogs, routes and API targets that reset/wipe/reseed the whole application
  (`RESET DB`, `/system/reset`, `/seed`) are never run (`blocked_system`); `init
  --allow-system-reset` lifts this for a lab that wants it.
- **v3.1.3 (finishing flows)**: dialogs are handled one after the other until none is open
  (confirm -> alert -> ...: alerts are closed, prompts get a value). An in-page confirmation opened by
  an edit/delete (a modal "Delete" / "Yes" / "Confirm", or the Delete item of a row menu) is clicked
  right away as part of the same flow. A delete that was clicked and confirmed but sent no write
  call and whose control is still there is clicked once more as a DOM click (overlay, handler on
  the element). Late order: edits, then deletes from the deepest screen up (a report before the
  project that holds it), row deletes before the screen's own delete, bulk last.
- **v3.1.4 (nothing filtered, nothing blocked)**: every request of the target is inventoried:
  scripts, styles, images, fonts (`runtime-asset`, kept out of the crawl's own learning) and
  socket.io / realtime calls (APIs like any other). A write is never an asset whatever its path ends
  with (`DELETE /api/attachments/photo.png`), and a path segment that is an uploaded file name is a
  record id (`/attachments/{id}`). A named control drawn with a zero-size box and no ref inside a
  visible row (shown only on hover: "Remove Member", a row trash icon) belongs to that screen: the
  engine hovers the row, and clicks it from the DOM inside the row if it still has no ref; repeated
  and hover row deletes run before the screen's own delete. Whole-application wipes ("RESET DB",
  "Reset data", "Clear all data", 初期化, every button of a page whose address is the wipe such as
  `/resetData.php`, a link to it, their confirm dialogs, wipe-looking API targets) are not blocked:
  they run at the very end, after every other action and before the logout (`init
  --block-system-reset` skips them, `--allow-system-reset` runs them where met); a wipe that ends the
  session ends the run. In free mode account deletion runs too, as the very last action (`init
  --keep-account` skips it), edits/deletes are also tried in the logged-out sweep, and a delete never
  becomes `skipped_destructive`: the agent re-creates the data, reveals and clicks it, or asks the
  operator. A screen reached while the agent worked on an API target is restored by its own address.
- **What goes to HELP**: submit/flow/subgoal/edit/delete/terminal actions the engine could not
  find, enable or get accepted, a password change, and API targets nobody reached (`GOAL`, at
  most 12, created when the queue runs empty). Plain clicks the engine could not do are
  retried once in the final pass instead. At most 40 HELP items wait at a time.
- **Recon**: reads the scripts the browser loaded (same origin, from the cache) and lists
  string literals that look like API paths (`/api/…`, `/rest/…`, `/graphql`, `/v1/…`, or any
  path passed to `.get/.post/.put/.patch/.delete(` or given a `method:`), and router paths
  (`path: '…'`). API paths become targets; routes without parameters that are not already a
  known screen become direct-navigation actions on the root screen (login/sign-in routes are
  skipped while logged in). Runs again when new script bundles have loaded.
- **Choice of the next action (`--strategy coverage`)**: flows (stack) first; then, from the
  queue, an epsilon share (`--epsilon 0.15`) of uniformly random picks, otherwise the highest
  score = 2 x Thompson sample of the kind's success rate (new API or new screen) + 2.5 if the
  action is on the screen the browser is on (no restore) or 0.8 if one `goto` reaches it + 0.5
  same address template + 1.5 if its words match a target not yet sent + 1 if no control with
  that role and name was executed anywhere + 0.5 on screens that show the run marker − 0.05 x
  depth. `bfs_dfs` keeps the v2 order.

- **Screen identity**: URL template (ids → `{id}`, query values dropped, hash routes kept) + the set of control tokens (role + normalised name; links by target template; digits normalised so `Your Basket 3` = `Your Basket 0`).
- **Order**: controls sorted top→bottom then left→right (12 px row tolerance) when `snapshot --boxes` is available, else document order.
- **BFS / DFS**: new screens' controls go to the BFS queue. A control named like a flow step (checkout, continue, next inside a form, place order, register…) starts a flow: the next screens' controls go on the DFS stack until the flow is exhausted. Retries and subgoals also use the stack so they run immediately.
- **De-duplication**: header/nav/footer controls and links are registered once for the whole run; repeated tiles on one screen keep one representative; two tiles of the same kind leading to the same screen type skip the rest; a menu/modal opened in place inherits the controls under it instead of re-registering them; controls that appear later on a known screen are added (`state_refreshed`).
- **Stale screens**: after 6 actions in a row on a screen produce nothing new, the rest of that screen's controls move to the low-priority list.
- **Ownership**: a create = 2xx POST (or PUT/PATCH whose body has the run marker) whose response contains `id`/`_id`/`uuid` (foreign keys such as `ProductId` are ignored; authentication endpoints are ignored). Owned pair = (last non-id path segment of the create URL, id), e.g. `basketitems`/`12`. A watched write is allowed only when the URL contains that noun and every id after it, plus every `id` in the JSON body, is owned: `DELETE /api/Users/3` is blocked even if `items#3` is owned; a bulk body with one foreign id is blocked.
- **Edit forms**: a submit-like button on a screen whose text fields are mostly pre-filled, or whose URL carries an id with pre-filled fields, is classified `modify`.
- **Phases**: crawl → final pass (re-try parked actions, up to 2 passes while progress is made) → late (destructive) → one extra crawl round if the late phase revealed screens → terminal (password change only if allowed, account deletion never, exactly one logout, last) → anon (controls that appear only when logged out: sign-up, login page; login submits skipped; budget `--anon-actions`) → done.
- **Page chrome learned from repetition**: a control (role + name) seen at the same place on screens of 3+ different URL templates is treated as toolbar/menu: it is executed once, its other copies are `dup`, and screens it opens count as top-level (depth 1). Since v3 this also applies inside flows (the toolbar of every checkout step is crawled once); wizard buttons (Continue/Next/Checkout) and controls inside forms are never merged this way.
- **Restore on single-page apps**: before going to the anchor the ledger presses Escape (closes drawers/menus/dialogs) and reloads when the anchor is the same document (`#/route` change only), then waits one more settle period if the page or the next replay control is not there yet.
- **Menus never start flows**: names like "Show … Menu" / "Go to … page" open things; only real flow controls (Checkout, Place order, Continue, Register…) start a DFS flow.
- **Session checks**: login-page URL → lost; auth marker visible → ok; marker hidden → the login keys found in browser storage at `init` decide; no keys → the marker decides.
- **Links vs. writes**: a link named Edit/Update only opens a page (`nav`); the Save button behind it is the edit. Links to the same URL template with different verbs (`Add to favorites` / `Remove`) are different controls.
- **Forms and parameters**: every harvest lists the page's `<form>` elements (method, action, input names incl. hidden ones). Query names and request-body names (JSON keys or form fields) of captured calls are recorded too.

## F. Tuning (`init` options)

`--max-actions 600 --max-states 250 --max-depth 8 --stale-k 6 --max-retries 2
--max-subgoal-depth 3 --max-final-passes 2 --sibling-keep 1 --settle 1.0`
`--strategy coverage` (default, v3) | `bfs_dfs` (v2 order) | `bfs` | `dfs` · `--epsilon 0.15` (random share of picks)
`--lab-captcha deny|allow` (allow: answer arithmetic CAPTCHAs) · `--allow-account-delete` (free mode: delete the account as the very last action)
`--destructive late|skip|inline|free` (`free`: no guard, edits inline, deletes/bulk at the end on any record, password change allowed (HELP item, same password); disposable labs only) · `--allow-password-change` (other modes, lab only; change it back immediately)
`--login-url-re` (regex of the login page URL) · `--auth-marker` (regex of a logged-in-only control)
`--no-anon-sweep` (skip the logged-out sweep) · `--anon-actions 25` (its budget)

Slow app: raise `--settle` to 2–3 s. Huge app: lower `--max-depth`, keep `--sibling-keep 1`.

## G. Troubleshooting

| Symptom | Fix |
|---|---|
| `harvest` prints `ERROR could not read location.href` | `playwright-cli list`; if the session is gone, `PW open <TARGET_URL>` then `CS relogin` |
| `RESULT` always `SAME` after clicks that clearly change the page | raise `--settle` (re-init is not needed: pass `--settle 2` to `harvest`) |
| `locate` → `NOTFOUND` everywhere | the snapshot is stale: `PW snapshot --filename=<OUT>/snaps/current.yaml` |
| No APIs recorded although the app calls them | check `SCOPE` (the API may live on another host, e.g. `api.example.com`): add it and re-run; ScopeWeaver's Traffic view is a second source to compare |
| Multi-page (non-SPA) app: form posts missing | the POST is the page navigation itself; cross-check in ScopeWeaver Traffic and add it with `api --file` from a saved `PW requests --static` output |
| `harvest` cannot run at all | manual fallback: `PW requests --filter=<scope> > <OUT>/tmp/r.txt`, `CS api --file <OUT>/tmp/r.txt --action A`, `PW requests --clear`, `PW eval "location.href"`, `PW snapshot --filename=<OUT>/snaps/current.yaml`, `CS observe --url <url> --snapshot <OUT>/snaps/current.yaml --from A` |
| The same flow keeps failing on one step | let the retry limit log it; do not loop by hand |
| `grep '^VERSION' cs.py` is not `2.10`, or `CS guard on` / `CS owncheck` is "invalid choice" | an old `crawlstate.py` is installed: copy `scripts/crawlstate.py` from the current skill package over `<skills>/api-recon/scripts/` and start a new run |
| `playwright-cli open` fails with "Chromium distribution 'chrome' is not found" | `playwright-cli` was called directly: use `PW` (`CS pw --session <SES> --`), which sets `PLAYWRIGHT_MCP_BROWSER=chromium` (an env var in docker-compose does not reach agents) |
| `playwright-cli open` fails with "Executable doesn't exist … chromium-1255" | the image predates the Dockerfile line that installs `@playwright/cli`'s own Chromium: rebuild the image |
| form POSTs / page loads missing from `api_list.txt` | newer playwright-cli hides navigations as "static"; v2.2+ re-reads with `--static` automatically, so check the VERSION |
| `playwright-cli open` fails with "Running as root without --no-sandbox" | create `.playwright/cli.config.json` in the working directory: `{"browser":{"launchOptions":{"chromiumSandbox":false}}}` |
| Refs look like `f1e13` instead of `e13` | normal after a reload or with frames; use them as given |
| `GUARD UNVERIFIED` | read the detail: `run-code` not available in this playwright-cli, or the probe returned something other than 409. Continue with the `owncheck`-only policy of SKILL.md §7; mention it in the final answer |
| `NOT_OWNED` although the row is yours | the record has no visible marker and no id in its link/URL (e.g. basket rows). With a verified guard click it: the guard lets the write through only if the id is owned |
| Managed crawl: `CS managed` prints `ERROR managed proxy did not answer` | the operator's tagging proxy is down or the console was stopped: stop and report (the operator creates a new batch) |
| Managed crawl: login answers `403 Request outside project policy: POST /…` | that path is not in `write_allow`: stop and report the exact `METHOD /path`; the operator adds it to the project's allowed POST paths |
| Managed crawl, HTTPS target: every API is listed out of scope / `api_list` empty | ledger older than 2.7 (`host:443` did not match `https://host/`); or `SCOPE` names another host: use the host of `target` |
| Managed crawl, HTTPS target: browser shows `ERR_CERT_AUTHORITY_INVALID` | browser opened without the ledger's settings (`playwright-cli` called directly): `CS pw -- close`, `CS pw -- open <TARGET_URL>` |
| Every `restore` answers `MISMATCH similarity≈0.1`; snapshot shows almost only one dialog; clicks fail with `intercepts pointer events` | a modal overlay (welcome/tour dialog) was closed with Escape and returns on every load. From 2.9 `restore`/`relogin` close it with its own button; otherwise `CS overlay` |
| Managed crawl: `BUSY` / `LEDGER BUSY` | another worker of the same task drives this ledger (written < 4 min ago): end the intent, do not open a browser; it is taken over automatically once idle |
| Managed crawl: `RESUME` on a brand-new task | impossible from 2.7 on (one ledger per proxy session); with an older ledger the run resumed another task's `state.json` |
| Managed crawl: requests answered `407 Proxy authentication required` | ARTEX 7 proxy with authentication: the browser was opened without the private config. Always open with `CS pw -- open <url>` (it adds `--config`); `CS pw -- close` first if a browser is already open. `ERROR … credential is missing or invalid`: stop and report |
| Managed crawl: a new intent finds an empty browser | expected: each intent has its own `ARTEX_CRAWL_SESSION`. `CS pw -- open <TARGET_URL>`, `CS relogin`, `CS guard on`, then `CS next`; never `init` again |
