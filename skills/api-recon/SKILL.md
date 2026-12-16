---
name: api-recon
description: Invoke this skill when collecting a website's API endpoints. Use to crawl an authenticated web application through its UI within authorized scope and inventory every backend API the UI triggers (GET/POST/PUT/PATCH/DELETE), one role at a time. A deterministic engine (`CS run`) clicks, fills forms, picks options and confirms dialogs by itself, chooses the next action by expected API gain (targets read from the client-side JavaScript, learned gain per control kind, a random share) and hands the agent only what it cannot do (HELP). Flows run depth-first, data dependencies are resolved, logout always comes last, and every flow that could not be completed is recorded. Inventory only, no exploitation.
allowed-tools: Bash(playwright-cli:*) Bash(python3:*) Bash(mkdir:*) Bash(cp:*) Bash(ls:*) Bash(cat:*) Bash(head:*) Bash(tail:*) Bash(grep:*) Bash(jq:*) Bash(sleep:*) Bash(find:*) Bash(echo:*)
---

# UI API crawler v3 (coverage-guided engine, dependency-aware, session-safe)

You operate the target web app through its UI like a real user of ONE role and
record every API call the UI makes. The goal is a complete, reproducible API
inventory for that role. You are not testing for vulnerabilities.

Work is split between you and a bundled engine + state ledger, `scripts/crawlstate.py`:

| The engine (`CS run`) does, with no turn of yours | You (the agent) do |
|---|---|
| Reads API targets and SPA routes from the client-side JavaScript the browser loaded (recon) | Log in through the UI (setup, and when `NEED_LOGIN`) |
| Picks the next action by score: new controls, kinds that brought APIs so far, closeness to API targets not yet sent, plus a random share; flows depth-first | Handle the HELP items the engine hands you (`CS help`): forms it could not get accepted, controls it could not find or enable, API targets nobody reached |
| Clicks, follows links, fills and submits forms, picks options, answers file pickers and confirm dialogs, restores screens, re-logs in from the saved state | Decide what data a blocked flow needs (`need`) |
| Remembers every screen and control, de-duplicates (also toolbar controls inside flows) | Diagnose a control that stays disabled or hidden |
| Parks blocked actions, wakes them when data exists (it records created data itself) | Choose the failure reason and evidence |
| Keeps logout & co. for the very end, writes `failed_flows.jsonl` and the reports | |

**Never** keep the crawl tree in your head and never edit `state.json` by hand.
Run the engine (`CS run`), handle what it hands you (`CS help`), run it again.

## 0. Hard rules

1. **Scope.** Only interact with hosts in `SCOPE`. Off-scope navigation is undone automatically by `harvest`; never follow it on purpose.
2. **One role, one account** per run. Log in only with `ACCOUNT`. With `DESTRUCTIVE=free` the engine may submit a sign-up form (its API is part of the inventory), but never logs in with the new account; login forms met during the crawl are skipped.
3. **Never end the session early.** Logout, sign out, change password, delete/deactivate account, revoke sessions are deferred by the ledger to the terminal phase. If you meet another control that would end the session, do not click it: `CS terminal <A>`.
4. **Inventory only.** No payloads, no fuzzing, no ID guessing, no brute force. Fill forms with *valid, ordinary* data whose only purpose is to make the real API call fire.
5. **Edits and deletes.** `DESTRUCTIVE=free` (lab, `write_policy=lab_full`): any record may be edited or deleted, no ownership check (§7.1). Otherwise only data this run created (§7): in `late` mode edit/delete controls are deferred to the late phase and run under the strict browser write guard, bulk actions are never executed, and a pre-filled form of an existing record is an edit (`CS modify <A>`).
6. **No CAPTCHA/MFA solving.** Detect and log it (`blocked_captcha` / `blocked_mfa`). Exception: §6, lab arithmetic challenge when `LAB_CAPTCHA=allow`.
7. **Token discipline.** Never print snapshots, request bodies or `state.json` into the conversation. The ledger reads files; you read its one-line answers.
8. **Every action ends with exactly one of:** `harvest`, `retry`, `need`, `defer`, `mark`, `fail`, `terminal`. An action left without a verdict shows up as a warning in the report.

9. **One ledger per run.** Run `init` exactly once per `<OUT>`. Never re-run it, never move, rename or delete `state.json` or any file in `<OUT>`, never write your own crawl script. If a `CS` command fails or is unknown, read its message and §G of reference.md; if it still fails, stop and report the exact error instead of improvising.
10. **Client-side JavaScript may be used to choose what to explore; every API must still be triggered by a real UI action.** The engine's recon reads the scripts the browser already loaded and turns API-looking paths into targets and SPA routes into pages to open. A target counts only when a UI action sends it. Never call an endpoint yourself (no curl, no `fetch` in `eval`, no scripts against the target).

## 1. Run configuration (read from the task description)

| Key | Example | Meaning |
|---|---|---|
| `TARGET_URL` | `http://localhost:3000/#/` | start page |
| `SCOPE` | `localhost:3000` | comma-separated hosts (`*.example.com` allowed) |
| `ROLE` / `ROLE_RANK` | `admin` / `0` | role label; 0 = highest privilege |
| `ACCOUNT` | `{email, password}` | credentials of this role. If the description gives only the username, get the password with the `list_task_credentials` tool (the task's test accounts); never print it or write it to a file |
| `REFERENCE` | path to the highest role's `state.json` | only for lower roles |
| `RUN_ID` | `jshop-01` | shared by all role runs of one campaign |
| `LAB` | `yes` | disposable lab you may reset |
| `DESTRUCTIVE` | `late` / `skip` / `free` | edit & delete controls: `late` = at the end, only on data this run created (§7); `skip` = never; `free` = lab coverage mode: edits run inline, deletes and bulk actions run at the end on ANY record, no guard (§7.1) |
| `LAB_CAPTCHA` | `deny` (default) / `allow` | `allow`: the engine answers plain arithmetic CAPTCHAs (§6); default `allow` when `write_policy=lab_full` |
| `MAX_ACTIONS` / `MAX_DEPTH` | `600` / `8` | budget |
| `ANON_SWEEP` | `yes` (default) / `no` | crawl the logged-out pages after the final logout (§8.1); `no` → `init --no-anon-sweep` |

If `TARGET_URL`, `SCOPE`, `ROLE` or `ACCOUNT` is missing, stop and ask.
Use `DESTRUCTIVE=skip` when the run may not create or change data at all
(production). `late` is safe on a lab or an authorized test environment: only
records created by this run are ever edited or deleted.

**Paths used below** (write them out literally in every command; shell
variables do not survive between commands):

- `SKILL_DIR` = this skill's folder (normally `/app/skills/api-recon`; if not, `find / -path '*api-recon/scripts/crawlstate.py' 2>/dev/null | head -1`).
- `HOME` = your home directory: run `echo $HOME` once (normally `/app/data/exec-home`). `/app/data` itself is not writable for you (ARTEX agent isolation).
- `OUT` = `<HOME>/crawl/<RUN_ID>/<ROLE>`, e.g. `/app/data/exec-home/crawl/jshop-01/admin` (inside the data directory, so results persist on the host).
- `SES` = `crawl-<ROLE>` (browser session name). Managed crawl: never chosen by you (§1.1).
- `CS` = `python3 <OUT>/cs.py --out <OUT>`.
- `PW` = `CS pw --session <SES> --` (runs `playwright-cli -s=<SES>` with the browser settings the image needs; calling `playwright-cli` directly opens Google Chrome, which is not installed). Managed crawl: `CS pw --` (§1.1).

### 1.1 ARTEX managed crawl mode

The task is a **managed crawl** when its description starts with
`[ARTEX-MANAGED-CRAWL:<session>]` or the environment has `ARTEX_CRAWL_PROXY`
(check with `echo "$ARTEX_CRAWL_PROXY $ARTEX_CRAWL_SESSION $ARTEX_CRAWL_PROXY_AUTH_REQUIRED $HOME"`;
never echo `ARTEX_CRAWL_PROXY_PASSWORD`). The operator started a tagging proxy for
exactly one account and role, outside this container; every browser request must
go through it. In this mode the rules below replace the matching parts of §1–§2:

1. **Who am I.** `python3 <SKILL_DIR>/scripts/crawlstate.py --out <HOME>/crawl managed`
   asks the proxy and prints:
   `MANAGED session=… proxy=… proxy_auth=required|none account=… role=… target=… project=… write_policy=… methods=… write_allow=…`,
   then `RUN_ID=<project>-<proxy session>`, `OUT=<HOME>/crawl/<RUN_ID>/<role>`,
   zero or more `PEER rank=… role=… phase=… state=…` lines (ledgers of other accounts of
   the same project) and `FRESH`, `RESUME` or `BUSY`.
   **`BUSY`** (or `LEDGER BUSY` from any later command): another worker of this task is
   already crawling this account. Do not open, use or close a browser, do not call the
   ledger again: end the intent and report `api-recon already running in <session>`.
   Only one worker drives a ledger; a ledger idle for 4 minutes can be taken over.
   `ERROR …` (proxy unreachable, session or credential missing): stop and report;
   never crawl without the proxy.
2. **Config.** If the description has a config block (`TARGET_URL`, `SCOPE`, `ROLE`,
   `ROLE_RANK`, `ACCOUNT`, `RUN_ID`, `WRITE_POLICY`, optionally `DESTRUCTIVE`,
   `ANON_SWEEP`, `REFERENCE`), read it; the proxy's line wins on account, role and
   target: if they differ, stop and report. Without a config block (ARTEX 7 crawl
   tasks carry only free operator text), take the values from the proxy's line:
   `TARGET_URL` = `target` (keep a `/#/` start route if the description names one),
   `SCOPE` = the host of `target`, plus `:port` only when `target` names a
   non-default port (`https://shop.example` → `shop.example`;
   `http://host.docker.internal:5000` → `host.docker.internal:5000`), `ROLE` = `role`,
   `ACCOUNT` = `account`, `RUN_ID` = the `RUN_ID=` line (never the bare project: two
   accounts of one role and every re-run need their own ledger), `ROLE_RANK` = `0`
   unless the description says otherwise, `WRITE_POLICY` = `write_policy`, `ANON_SWEEP` = `no`.
   `REFERENCE`: if the description names a reference role (or this role's rank is
   above 0), use the `state=` path of the `PEER` line with that role and `phase=done`;
   none: run without `--reference` and say so in the report.
   The password is never in the description: get it with the `list_task_credentials`
   tool (the entry whose username is `ACCOUNT`). Never print it, never write it to a file.
3. **Paths and preflight.** `OUT` = the `OUT=` line, written out literally;
   `mkdir -p <OUT> && cp <SKILL_DIR>/scripts/crawlstate.py <OUT>/cs.py`, then `CS managed`
   again: it ends with `FRESH` (do §2) or `RESUME` (do **Resume** in §2).
4. **Browser.** Never pass `-s=` yourself and never call `playwright-cli` directly:
   use `PW` = `CS pw --` (for example `CS pw -- open <TARGET_URL>`,
   `CS pw -- snapshot --filename=<OUT>/snaps/current.yaml`). It applies ARTEX's browser
   runtime configuration (the same as the playwright-cli skill): session
   `$ARTEX_CRAWL_SESSION`, Chromium, `TMPDIR=$HOME/pw-tmp/<hash of the session>`, and
   the proxy: through `PLAYWRIGHT_MCP_PROXY_SERVER`, or, when `proxy_auth=required`,
   through a private 0600 config (`proxy-config.json` in that TMPDIR, username
   `artex-crawl`) that `CS pw -- open` passes with `--config` and `CS pw -- close`
   deletes. Never `cat` that file. The ledger uses the same settings for every
   browser command it runs itself. `CS init` takes the session name from
   `ARTEX_CRAWL_SESSION`: leave out `--session`. A `407 Proxy authentication required`
   means the browser was opened without the config: `CS pw -- close`, `CS pw -- open <TARGET_URL>`;
   if it persists, stop and report.
5. **Write policy** (enforced by the proxy, not by you; you only adapt):
   - `read_only` (also every ARTEX 7 project policy: GET/HEAD plus POST to the
     operator's approved paths only): any other write is answered `403`
     (`Operation not allowed`, `Request outside project policy` or
     `Legacy operation not allowed`); nothing reaches the server. Use
     `--destructive skip`. Do not `produce` data (none is created). For a non-login
     `submit`: fill and click it **once** so the UI's write call is inventoried,
     `CS harvest --action <A>`, then
     `CS fail <A> --reason skipped_write_policy --detail "proxy 403"`. Never retry
     it, never `need` data for it. `GET_LINK` edit/delete links are never clicked.
     If the **login** call (or a step of it: 2FA, token refresh) gets 403, stop and
     report the exact `METHOD /path` from the 403 body
     (`Request outside project policy: POST /…`): the operator must add that path to
     the project's allowed POST paths (`write_allow` lists the current ones).
   - `lab_full` (the operator opted the project into lab writes): GET, HEAD, POST,
     PUT, PATCH, DELETE and OPTIONS are forwarded to the target on every in-scope
     path (disposable lab). Use `--destructive free --lab-captcha allow` unless the
     task says otherwise, and crawl normally.
   - Either policy: WebSocket to an `http://` target is refused by the proxy (apps
     like socket.io fall back to HTTP polling, which is inventoried); `wss://` works.
     Request bodies above 16 MiB are refused.
6. **Resume across intents.** Each intent gets a new browser session
   (`ARTEX_CRAWL_SESSION` changes) and an empty browser, but the same `OUT`. When
   `CS managed` says `RESUME`, follow **Resume** in §2 (with `PW` = `CS pw --`).
   The ledger follows the new session name by itself.
7. **Finish** as in §9, with `CS pw -- close` instead of `PW close`. Report `OUT`
   and the proxy identity line from step 1 (it holds no secret).
8. **Ending an intent before the crawl is done** (you are told to wrap up, or your
   budget is nearly used): run `CS release` as your last ledger command. The next
   worker can then continue at once instead of waiting 4 minutes for the ledger.

## 2. Setup (once per role run)

Managed crawl (§1.1): do steps 1–3 of §1.1 first; on `RESUME` skip this section.

**Resume (any mode).** A task often runs as several intents, each a fresh agent
with no memory of the last one. First check `ls <OUT>/state.json`. If it exists,
this role run is already initialised: **never run `init` again** (not even
`--force`) and skip the rest of this section. Instead:
`PW open <TARGET_URL>` (if it answers that the session is already open, just continue) →
`CS relogin` (on `NEED_LOGIN`: log in through the UI, `PW state-save <OUT>/auth.json`,
`CS session --event restored`) → `CS guard on` → `CS status` → continue the loop (§3)
with `CS run`. `relogin` also restores the tab's sessionStorage saved next to `auth.json`
(basket ids, wizard state), so the app behaves as right after the login.

```bash
mkdir -p <OUT>
cp <SKILL_DIR>/scripts/crawlstate.py <OUT>/cs.py
grep -m1 '^VERSION' <OUT>/cs.py        # must print VERSION = "3.1.4"; anything else: stop and report
playwright-cli --help 2>&1 | grep -E "^\s*requests" || echo "OLD playwright-cli: stop and report"
PW open <TARGET_URL>
```

1. **Log in through the UI** with `ACCOUNT`. Take a snapshot to a file and read only what you need: `PW snapshot --filename=<OUT>/tmp/login.yaml`, then `CS inputs --snapshot <OUT>/tmp/login.yaml` to get the field refs. Fill, submit. CAPTCHA/MFA on login → log it in your final answer and stop.
2. **Clear first-visit overlays** (welcome dialog, cookie banner, tour) with **their own
   close/dismiss button**, never with Escape: Escape hides a dialog without the app
   remembering it, so it comes back on every reload, blocks clicks and hides the whole
   page from snapshots (every `restore` then answers `MISMATCH similarity≈0.1`).
   `CS pw -- open|goto|reload` does this for you after every page load (`OVERLAY closed
   after load: …` = take a new snapshot), and a `CS pw -- click|fill|…` blocked because an
   overlay `intercepts pointer events` closes it and retries once (`OVERLAY closed: …`).
   `CS overlay` does the same on demand. `restore` and `relogin` close such overlays themselves
   after each page load and print `OVERLAY closed after load: …`.
3. **Pick an auth marker**: the accessible name of a control that is visible on the page **without opening any menu** and *only when logged in* (a basket/cart button, an avatar or account button that shows the user, a `Logout` button only if it is directly visible). Do not use items that live inside a closed menu or drawer: the ledger would think the session is lost on every screen. It must be a regex fragment, case-insensitive.
4. **Initialise the ledger** and save the session:

```bash
CS init --role <ROLE> --rank <ROLE_RANK> --run-id <RUN_ID> --target <TARGET_URL> \
   --scope <SCOPE> --session <SES> --auth-marker "<marker>" \
   --destructive <late|skip|free> --max-actions <MAX_ACTIONS> --max-depth <MAX_DEPTH> \
   [--lab-captcha allow] [--reference <REFERENCE>]
CS guard on
PW state-save <OUT>/auth.json
CS harvest
```

`CS guard on` installs the write guard in the browser and self-tests it with a
fake request that never reaches the server. Read its answer and remember it:
`GUARD VERIFIED`, `GUARD UNVERIFIED` (§7 tells you what changes) or `GUARD DISABLED` (free mode, §7.1).
`CS init` also records which browser-storage keys hold the login (token/session cookies and
localStorage entries). If it prints `WARN auth marker is NOT visible`, pick another marker and
run `init --force` once; otherwise the stored keys are used for session checks.
`CS harvest` with no `--action` registers the current screen as the root and
records the requests made so far (the login API included). `PW state-save` also
saves the tab's sessionStorage next to the state file.
If the browser session is ever re-opened (`PW open`), run `CS guard on` again.

## 3. The loop

```text
1. timeout 330 CS run --seconds 270      (one engine slice; prints only actions that found something)
2. read its last lines:
   RUN PAUSED ...               -> run `CS run` again (HELP items may be handled now or later)
   RUN HELP n action(s) ...     -> `CS help` until it prints NO_HELP (below), then `CS run`
   RUN STOPPED NEED_LOGIN ...   -> log in through the UI with ACCOUNT, `PW state-save <OUT>/auth.json`,
                                   `CS session --event restored`, then `CS run`
   RUN DONE ...                 -> finish (section 9)
3. repeat
```

If your shell tool allows longer commands, raise `--seconds` (keep `timeout` about 60 s
above it). One engine slice replaces dozens of manual rounds: do not drive the browser
yourself while `CS run` can continue. `CS status` (one line) shows where the crawl is.

The first `run` reads the client-side JavaScript (`RECON scripts=… api_targets=…
routes_queued=…`): API-looking paths become targets that steer the choice of the next
action, and SPA routes no link leads to are opened directly (their endpoints are marked
`runtime-hidden-route` in the inventory). It reads again when new script bundles load.

**HELP items** are actions the engine could not do: a form it could not get accepted, a
control it could not find or that stays disabled, a password change (needs the real
password), or an API target from the code that no action has sent (`GOAL`). The engine
keeps crawling everything else; before the terminal phase (logout) it stops with
`RUN HELP` until the list is empty. For each item:

```text
CS help                      -> HELP <A> (<n> more) why: <reason>, then the same lines as `CS step`
                                (NEXT {json}, RESTORE/DIRECT, LOCATE REF eN | NOTFOUND ...)
execute <A> (section 4, diagnose per section 5), then close it with ONE verdict:
   CS harvest --action <A> | CS need <A> --needs <r> | CS fail <A> --reason <r> | CS retry ...
CS help                      -> next item ... until NO_HELP
```

- `GOAL <A>: make the application send METHOD /path …`: find the UI feature that sends
  it (menus, account pages, item details, forms), do it with `PW`, then
  `CS harvest --action <A>`. No UI feature sends it: `CS fail <A> --reason goal_not_reached`.
- You cannot solve an item: `CS fail <A> --reason <reason> --detail "<what you saw>"`.
  `CS help --list` shows all items; `CS help --waive` gives up all of them (logged).
- Password change: enter the CURRENT password and the same password as the new one,
  so the account stays usable; if the app refuses, `CS fail <A> --reason terminal_not_allowed`.

Manual tools (for HELP items and troubleshooting): `CS step` (next → relogin/restore →
locate in one call), `CS auto` (plain clicks only), `CS next`, `CS restore`, `CS locate`.
The steps they follow:

```text
1. CS next                                   -> one JSON line
2. if "at_ok": false and "direct" is present -> PW goto <direct>, skip 3-4, go to 5
   if "at_ok": false   -> CS restore --to <state> --action <A>
   if "flags" has RELOGIN_FIRST -> CS relogin (then restore if needed)
3. CS locate --action <A> --snapshot <OUT>/snaps/current.yaml
4. execute <A> according to its kind (§4); diagnose if DISABLED / NOTFOUND (§5)
5. CS harvest --action <A>
6. read the harvest output and react (§3.2)
```

### 3.1 What `next` gives you

```json
{"cmd":"ACT","action":"A24","kind":"flow","role":"button","name":"Checkout",
 "state":"S3","state_url":"http://.../#/basket","at_ok":true,"phase":"crawl",
 "flow":"checkout","depth":2,"retries":0,"flags":["DISABLED"],"hint":"..."}
```

- `phase`: `crawl` → `final_pass` → `late` (edits, then deletes; §7) → `terminal` (logout last) → `anon` (logged-out sweep, §8.1) → `done`. The ledger switches phases itself.
- `guard`: `verified:normal` / `verified:strict` / `unverified` / `off` (§7).
- `flow` set ⇒ you are inside a multi-step flow; the ledger serves its steps depth-first. Just keep following `next`.
- `kind: subgoal` ⇒ you are creating data another action needs (§6).
- `direct` (plain in-scope links only): opening this URL is the same as clicking the link. Use it whenever the browser is not on the action's screen, and as the fallback when `restore` fails, instead of logging `restore_failed`.
- `restore` (present when `at_ok` is false) shows how the ledger will bring the browser back: open `anchor_url`, then replay the listed actions. `CS restore` does this for you.

`restore` answers:
- `MATCH` / `MATCH_BY_ELEMENT` → continue. (`NOTE n new control(s)` = the ledger added controls that appeared since the first visit.)
- `SESSION_LOST …` → §8, then `CS restore` again.
- `MISMATCH …` → `CS relogin`, `CS restore` again; still `MISMATCH` → if `next` gave `direct`, `PW goto <direct>` and harvest; otherwise `CS fail <A> --reason restore_failed --detail "<restore output>"` and go to step 1.

`locate` answers `REF eN`, `REF eN DISABLED`, or `NOTFOUND … closest=[…]`.
`<OUT>/snaps/current.yaml` is refreshed by `harvest`, `restore` and `relogin`.
If you changed the page yourself since (filled fields, opened a menu), refresh
it first: `PW snapshot --filename=<OUT>/snaps/current.yaml`.

### 3.2 Reading `harvest`

```text
RESULT NEW S14 url=http://.../#/address/create
INFO {"elements": 21, "disabled": 1, "new": 9, "terminal": 0, ...}
APIS requests=3 new=1
  + NEW POST /api/Addresss [201]
  = PUT /rest/basket/{id} [200]
SESSION OK
```

- `RESULT` = `NEW` (new screen, its controls queued), `KNOWN` (seen before), `SAME` (page unchanged), `TEMPLATE` (same kind of screen as one already crawled, e.g. product 2 vs product 1), `CAPPED` (screen budget reached).
- `+ NEW …` lines are endpoints seen for the first time (their full request/response is saved to `<OUT>/req/`). `= …` lines are write calls to endpoints already known; both tell you whether data was created or consumed.
- Ownership lines (automatic, issue 3): `OWNED + items#3` (the run created it: its id is now in the ledger and the guard), `OWNED - items#3 deleted`, `BLOCKED DELETE …` (the guard stopped a write to data the run did not create; the endpoint is recorded, nothing reached the server), `!!! OWNERSHIP_VIOLATION …` (a write reached data the run did not create: stop all editing/deleting, finish the crawl and report it prominently).
- React:
  - **Data created** (a 2xx POST/PUT that added something: basket item, address, card, review, upload…) → `CS produce --resource <name> --by <A>`. Use the resource names of §6.
  - **Data consumed** (order placed empties the basket, item deleted…) → `CS consume --resource <name>`.
  - **A submit produced no write call** and the page shows a validation message → fix the data once and `CS retry <A> --reason validation_failed --detail "<message>"`, then execute again when `next` hands it back. After the retry limit the ledger logs it.
  - **File pickers**: if a click answers with `File chooser` / `Modal state`, give it a test file: `PW upload <OUT>/tmp/swtest-upload.png` (images) or `<OUT>/tmp/swtest-upload.pdf` (documents) — `init` creates both — then finish the form and submit. If you forget, the ledger answers a blocking chooser with the PNG itself so the browser never stays stuck.
  - `FORMS +n` → the ledger inventoried n form endpoints (method, action, parameter names) on this screen. Nothing to do.
  - `WARN_NO_REQUEST` → the click did not send anything (validation message, element not really clicked, dialog closed). Look at the screen, fix, `CS retry <A>`; if it is truly a client-only control, leave it. Never report such an action as done "on paper".
  - `SESSION LOST` → §8.
  - `401x…` in `APIS` without `SESSION LOST` → check the auth marker once (`CS authcheck --snapshot <OUT>/snaps/current.yaml --url <url>`); if `NOT_AUTHED` go to §8.
  - `DIALOG_OPEN` → `PW dialog-dismiss` (or `dialog-accept` only for the intended late-phase destructive action), then `CS harvest --action <A>` again. A `[prompt]` dialog is an input: `PW dialog-accept "<value>"` (an empty accept sends nothing). A dialog that resets or wipes the whole application data: dismiss it during the crawl and `CS terminal <A>` (it runs at the very end); accept it in the terminal phase. Dialogs can come one after the other (confirm, then an alert "Deleted"): handle each until none is open, then harvest. An in-page confirmation (a modal with Delete / Yes / Confirm) opened by your edit/delete is part of the same flow: confirm it right away.
- An action you never closed is handed out **once more** by the next `next`; if it is abandoned again it is closed as `no_verdict`. Always finish each action with one verdict.
- `mark <A> --status done` is refused for submit/edit/delete/flow controls that were never harvested: click them and `harvest`, or `fail` with a reason.
- Every ~25 actions run `CS status` (one line) to keep your bearings. Nothing else is needed between actions.

## 4. Executing an action by kind

Use the ref from `locate`.

| kind | What to do |
|---|---|
| `nav`, `click`, `flow`, `paginate`, `low`, `subgoal` | `PW click <ref>` |
| `submit` | `CS inputs --snapshot <OUT>/snaps/current.yaml` → if it prints `NOTE fields are pre-filled` and this is an existing record, `CS modify <A>` and stop here. Otherwise fill **every** field with valid data (reference.md §A), check required boxes (terms), pick one radio per group, choose a non-default option in each select → refresh snapshot → `CS locate` again → `PW click <ref>` |
| `modify`, `destructive` (late phase only) | §7 |
| `bulk` | never handed out (logged as `skipped_bulk`) |
| `search` | `PW fill <ref> "<a term seen on the site, e.g. a product name>"` then `PW press Enter` |
| `select` (standalone: sort, filter, page size) | `PW snapshot <ref> --filename=<OUT>/tmp/opts.yaml` to see options; `PW select <ref> "<first non-default>"` |
| `toggle` (standalone checkbox/radio/switch) | `PW check <ref>` (or `PW click <ref>`) |
| `terminal` (terminal phase only) | `PW click <ref>` (open the account menu first if the control lives in it); `CS harvest --action <A>`; if the hint says LAST → finish (§9); otherwise `CS relogin` |

Free-text fields: always include the run marker `SWTEST-<RUN_ID>` (e.g. name
`SWTEST-jshop-01 Tester`, comment `SWTEST-jshop-01 test comment`). It makes the
data you create recognisable later (§7).

If a click opens a **new tab**: `PW tab-list`, harvest in the new tab if it is
in scope, then `PW tab-close` and continue.

## 5. Diagnosis: the control is disabled, hidden or missing

A control that cannot be used is **never** silently skipped. Walk this ladder
and stop at the first step that explains it:

| # | Check | Signals | Do | Verdict |
|---|---|---|---|---|
| 1 | Still loading | spinner, skeleton, empty area that fills later | `sleep 2`, refresh snapshot, `CS locate` | — |
| 2 | Covered / collapsed | `NOTFOUND`, flag `HIDDEN`, control lives in a closed menu, hamburger, hover menu, inactive tab, accordion, off-screen | open the parent menu / tab / panel, hover the parent, `PW eval "window.scrollTo(0, document.body.scrollHeight)"`, `PW resize 1920 1080`; refresh snapshot; `CS locate` | execute if found |
| 3 | Form not complete | `DISABLED` and `CS inputs` shows empty required fields, unchecked terms, no radio selected, no option chosen | fill / check / select, refresh snapshot, `CS locate` | execute if enabled |
| 4 | Data missing | counters at 0, empty list/table/"no items", a select or radio group with no options, the control belongs to a row that is not there (e.g. `Remove` with an empty basket) | `CS need <A> --needs <resource> --evidence "<what you saw>"` | ledger decides |
| 5 | Role restriction | lower-role run and the reference role could use it, or the UI says not authorised / admin only / lock icon | `CS mark <A> --status hidden_by_role --evidence "<what you saw>"` | finding for authz tests |
| 6 | Unknown | none of the above | collect attributes: `PW eval "el => ({d: el.disabled, ad: el.getAttribute('aria-disabled'), cls: el.className, title: el.title, disp: getComputedStyle(el).display})" <ref>`; then `CS defer <A> --evidence "<attributes>"` | retried in the final pass |

Notes:
- Step 3 is the most common cause. Many buttons stay disabled until the form is valid.
- `NOTFOUND` for an ordinary control (not hidden, not data-dependent) after steps 1–2: `CS retry <A> --reason element_not_found --detail "<closest names>"`.
- If a control stays unusable to the end, the report suggests importing a static endpoint list; its endpoints are imported as "static, not executed" (§9).

## 6. Data dependencies between flows

When a flow cannot continue because data does not exist yet (checkout with an
empty basket, "Continue" with no saved address, "Pay" with no card), call
`need`. The ledger answers:

- `SUBGOAL <A'> creates '<resource>'` → `next` will hand you `A'` (`kind: subgoal`), a copy of a control known to create that data, followed by the blocked action. Execute the subgoal (fill its form if it opens one; the ledger queues that form's submit for you), then `CS produce --resource <name> --by <the action that made the 2xx write call>`.
- `WAIT_NO_PRODUCER` / `WAIT_SUBGOAL_DEPTH` / `WAIT_MAX_RETRIES` → the action is parked; continue with `next`. It is woken automatically when you `produce` that resource, and retried once more in the final pass. Still blocked at the end → logged as `unmet_precondition` with what was missing.
- `READY` → the data already exists; the action is next again.

Resource names (reuse them, invent new snake_case names only for app-specific data):
`basket_item`, `address`, `payment_card`, `delivery_method`, `order`,
`wishlist_item`, `review`, `file_upload`, `coupon_code`, `saved_search`,
`project`, `user_invite`, `api_key`, `comment`, `ticket`.

Always `produce` when you see data created, even outside a subgoal: it teaches
the ledger which control creates what, so later subgoals reuse it.

The ledger limits subgoal depth (3), retries (2) and detects dependency cycles.

**LAB_CAPTCHA.** A form protected by a CAPTCHA: `CS fail <A> --reason blocked_captcha --detail "<type>"`.
Only if the task says `LAB_CAPTCHA=allow` and the challenge is a plain
arithmetic question in a deliberately vulnerable lab (e.g. Juice Shop's
"What is 7+3?"), answer it and continue.

## 7. Ownership: edit and delete only what this run created (issue 3)

Why: crawling as a privileged role, one wrong click can destroy real data.
The rule has no exception: **an existing record you did not create is never
modified or deleted.** Three layers enforce it; you are one of them.

**Layer 1: the ledger knows what you created.** Every successful create call
(a 2xx POST, or a PUT/PATCH carrying your marker) has its response read; the
returned `id` is stored (server-rendered apps: a form POST answered with
`302 Location: /drafts/5/edit` registers `drafts#5`) with its resource noun (`items#3`, `basketitems#12`) in
`<OUT>/owned_resources.json`. You see it as `OWNED +` in `harvest`. Your marker
`SWTEST-<RUN_ID>` in every free-text field makes those records recognisable on
screen too.

**Layer 2: the browser write guard** (`CS guard on`, §2). It runs inside the
browser and answers every in-scope request before it leaves:

| Mode | When | Blocks unless the target id is owned |
|---|---|---|
| normal | whole crawl | DELETE; PUT/PATCH whose URL ends with an id or whose body carries `id`; POST/GET to `…/{id}/delete|remove|cancel…` |
| strict | edit/delete actions and the screens they open (edit form, confirm dialog) | every write |

A blocked request gets a fake `409` in the browser, the endpoint is still
recorded (`BLOCKED` in `harvest`, `blocked-not-executed` in `api_list.txt`),
and nothing reaches the server. The ledger switches modes for you.

**Layer 3: you.** Edit (`modify`) and delete (`destructive`) actions arrive in
the late phase, edits first. For each:

1. `CS owncheck --action <A> --pick` checks every same-name control on the screen and returns one whose row/card shows your marker or whose link/URL carries an owned id.
   - `OWNED REF eN` → click **that** ref (not the one from `locate`); then follow the screens it opens: the ledger serves their buttons next (strict mode); fill edit forms keeping your marker; accept a confirm dialog only here.
   - `NOT_OWNED` → create one first: `CS need <A> --needs <resource>` (create-then-destroy). The ledger runs a producer subgoal, then hands `<A>` back; `owncheck` again.
   - Still `NOT_OWNED` after that (no way to create one):
     - guard `VERIFIED` and the action is **not** flagged `GET_LINK` → you may click the first candidate: the strict guard blocks the write and records the endpoint (this is how edit/delete endpoints of data you must not touch are still inventoried);
     - flag `GET_LINK` (a plain link such as `/favorites/toggle/12`, `/items/3/remove`) → the guard cannot stop a GET navigation: never click a non-owned one, `CS fail <A> --reason skipped_not_owned`;
     - guard `UNVERIFIED` → do not click: `CS fail <A> --reason skipped_not_owned --detail "<why>"`.
2. `harvest` as usual. If it prints `OWNERSHIP_VIOLATION`, the ledger has already disabled every remaining edit/delete action: finish the crawl and put the violation at the top of your final answer.

Also:
- An edit form you reach during the crawl (fields already filled with an existing record, or an id in the URL) is classified `modify` automatically; if you spot one the ledger missed, `CS modify <A>`.
- Never type into a pre-filled form of a record you did not create, even to "test" it.
- `CS owned` lists what the run created; `summary.md` lists what is left over at the end. On a lab you may delete leftovers you created (only those) before logging out.

### 7.1 `DESTRUCTIVE=free` (disposable lab, maximum API coverage)

Use only on a lab you can reset (managed crawl: `write_policy=lab_full`). Everything in §7
is switched off and the engine does the edits and deletes itself:

- `CS guard on` answers `GUARD DISABLED`; nothing is blocked, no owncheck is needed, no violation is raised.
- **Edits** (`modify`, pre-filled forms, `Save changes`) run inline during the crawl like any form: fill valid data (keep the `SWTEST-<RUN_ID>` marker in text fields) and submit.
- **Deletes and bulk actions** still wait for the late phase, so they cannot remove data other flows need: order = edits → deletes → bulk ("delete all", "empty cart") last. Click them on any row, accept their confirm dialog.
- A delete that reaches you as a HELP item (control not found, restore failed, an API target such as `ANY /api/photo/delete`) is work to do, not a risk to avoid: reveal the control (open its row menu "⋮ / more", hover the row, open the record), click it, harvest. Never mark it `skipped_destructive` in this mode. Deleting records is what free mode is for. If the data a delete needs is gone, create it again through the UI first (the producer action, an upload, a new comment), then delete it. Free mode forbids nothing; a whole-application wipe only waits for the end of the run. If a platform reviewer or an operation constraint refuses one of your commands, do not guess a rule from it and do not skip the item: `ask_operator` with the command and the refusal, and wait.
- Toggle links (`/favorites/toggle/12`, add/remove in one URL) are clicked like any link.
- Still deferred to the very end so the crawl does not destroy its own ground (not for data safety): password change (HELP item: keep the same password), then whole-application wipes (RESET DB, `/resetData.php`, a "Reset data" link: after every other action; `init --block-system-reset` skips them), then the logout, then account deletion (after the logout and a relogin, the very last action; `init --keep-account` skips it). A wipe that ends the session ends the run: do not log in again.
- Nothing the target sends is filtered out of the inventory: scripts, styles, images, fonts and socket.io calls are listed too (assets as `runtime-asset`).
- `owned_resources.json` still lists what the run created, for information.

## 8. Session safety

`harvest`, `restore` and `relogin` check the session (login URL or missing
auth marker).

When the session is lost **outside** the terminal phase:

1. `CS session --event lost --action <A>` (the ledger re-classifies `<A>` as session-ending so it is never repeated before the end)
2. `CS relogin`
   - `RESTORED` → continue with `next`.
   - `NEED_LOGIN` → log in through the UI with `ACCOUNT`, `PW state-save <OUT>/auth.json`, `CS session --event restored`, continue.
   - login impossible (CAPTCHA, MFA, locked account) → `CS session --event relogin_failed --action <A>`, then finish (§9) and say so.

In the terminal phase a lost session is expected: follow the hint (relogin
between terminal actions). After the **final logout** `harvest` prints
`SESSION ENDED`: do **not** relogin, just continue with `next` (§8.1).

### 8.1 Logged-out sweep (`phase: anon`)

Some endpoints exist only for a visitor who is **not** logged in (sign-up,
login page, password reset request). Even the highest-privilege account never
sees them while logged in. After the final logout the ledger serves the new
controls of the logged-out pages for a short budget (default 25 actions):

- `harvest` prints `SESSION ANON`: expected, never relogin, never run `relogin`.
- Login forms are skipped by the ledger (`anon_login_skipped`); you never log in again.
- Sign-up / public forms: fill valid data with the run marker (usernames:
  letters, digits, `-`, `_`, `.` only, e.g. `swtest-<RUN_ID>`; passwords ≥ 8 chars), submit, harvest.
- When `next` says `DONE`, finish (§9).

## 9. Finish

1. `CS report` → writes `summary.md`, `failed_summary.md`, `api_list.txt`, **`api_list.xlsx`** (+ `hidden_by_role.json` if `REFERENCE` was given).
   The inventory has three sources: `runtime` (request really sent), `form-not-submitted` (a `<form>` seen on a screen, with its parameter names, including hidden inputs) and `ui-link-not-captured` (a link seen but never requested). `summary.md` also lists endpoints that answered **5xx**.
   (`CS score` exists for the operator, who compares the inventory with a route list after the run. Do not look for such a list and do not run it yourself.)
2. If `failed_summary.md` ends with the static-discovery suggestion, look for an OpenAPI/Swagger document on an in-scope host (`/openapi.json`, `/swagger.json`, `/v3/api-docs`, `/api-docs`; only these few GETs, no other probing). If one answers with JSON, turn it into a `METHOD /path` list and import it:

   ```bash
   python3 -c "import json,sys,urllib.request as u; d=json.load(u.urlopen(sys.argv[1])); print('\n'.join(m.upper()+' '+p for p,ops in d.get('paths',{}).items() for m in ops if m.lower() in ('get','post','put','patch','delete')))" <spec_url> > <OUT>/tmp/static.txt
   CS static --file <OUT>/tmp/static.txt
   CS report
   ```

   No such document: leave the suggestion in the report, never guess paths.
3. Register the endpoints as ScopeWeaver assets with `insert_assets` if the tool is available (method + path template per endpoint, source = api-recon, role).
4. `PW close`.
5. Final answer: role, endpoints by method, flows completed, failed/blocked/skipped counts by reason, ownership (guard status, records created/deleted, writes blocked, **violations**), findings (`hidden_by_role`), and the `OUT` path. Do not paste file contents.

## 10. Several roles (reference-first)

- Run the highest-privilege role first (`ROLE_RANK=0`, no `REFERENCE`). Its `state.json` is the reference.
- Then each lower role with `--reference <HOME>/crawl/<RUN_ID>/<top_role>/state.json` (managed crawl: the top role's `PEER … state=` path, §1.1). Its report lists views, controls and APIs the reference role had and this role did not see: candidates for BFLA testing. The same API appearing in several roles is expected; the ledger never merges across roles.
- One role at a time, with ScopeWeaver workers set to 1 for crawl tasks (parallel workers would share one browser and one account).
- On a lab, reset the app between role runs if earlier runs changed shared data.

See `reference.md` for: valid form data, the ledger's command reference,
failure reasons, output files, tuning, and troubleshooting.
