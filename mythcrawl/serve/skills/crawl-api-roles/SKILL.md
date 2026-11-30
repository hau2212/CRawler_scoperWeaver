---
name: crawl-api-roles
description: Use to inventory every API of a web app for each authorized role/account (pre-assessment), driving the MythCrawl MCP tools (mcp__mythcrawl__*) with per-role tagging, held write requests and Burp cross-checks.
mcps: mythcrawl, burp
---

# Crawl API by role (MythCrawl)

Goal: for every configured role, find as many backend APIs as possible (method, normalized path, parameters,
sample request) and record which role reaches which API. Every request must carry the correct role tags —
MythCrawl guarantees that; your job is to decide **where to go next** and to solve what the deterministic
sweep could not.

This skill inventories APIs only. No vulnerability testing, injection, brute force, fuzzing or exploitation.

## Tools

| Tool | Use |
|---|---|
| `mcp__mythcrawl__start_session(target_url?, roles?, extra_scope_hosts?)` | Opens one logged-in browser + one tagged egress port per role. Credentials live in MythCrawl's config — never ask for or handle passwords/tokens. |
| `mcp__mythcrawl__auto_crawl(roles?, max_minutes?)` | **Always first.** One call does all deterministic work for every role in parallel: static API map (JS call sites with real methods, source maps, OpenAPI), UI sweep, bulk GET verification per role (reached / denied / absent, `{id}` filled with real ids). |
| `mcp__mythcrawl__crawl_sweep(role, max_minutes?)` | Re-sweep one role only (e.g. after the user changed something). `auto_crawl` already did it. |
| `mcp__mythcrawl__get_gaps(role)` | What the sweep could not do + endpoints only seen in JS/OpenAPI + pending held writes. Your work queue. |
| `mcp__mythcrawl__page_snapshot / navigate / click / fill_form` | Drive the role's browser precisely. |
| `mcp__mythcrawl__http_request(role, method, url, headers?, body?)` | Direct request as the role (GET/HEAD/OPTIONS are sent; other methods are held). |
| `mcp__mythcrawl__list_held_requests / send_held_request / reject_held_request` | Write requests. `send_held_request` is approved by a human before it runs. |
| `mcp__mythcrawl__list_endpoints(role?, contains?)` | Catalog so far. |
| `mcp__mythcrawl__get_report()` | Final Excel + summary (coverage, tag audit). |
| `mcp__mythcrawl__test_login(roles?)` | Only when the user asks to test logins, or a role failed: fresh login per role with the exact failure reason and a screenshot link. Report it verbatim; do not guess credentials or selectors. |
| `mcp__burp__get_proxy_http_history_regex` (if Burp MCP is connected) | Cross-check what Burp actually recorded. Read-only. |

## Hard rules

1. **All target traffic goes through `mcp__mythcrawl__*`.** Never use Bash/curl/wget/WebFetch/playwright-cli or
   `mcp__burp__send_*` against the target — they bypass the role ports, so requests would be untagged or carry the
   wrong session. Never add `X-Role-Tag`, `X-Account-Tag`, cookies or Authorization headers yourself.
2. Stay in scope. Out-of-scope URLs are refused; do not try to work around it.
3. Writes: POST/PUT/PATCH/DELETE are held. Call `send_held_request(held_id, reason)` only when sending reveals new
   API surface (e.g. the next step of a wizard) and is reversible/harmless. Write a precise reason. **Never** send
   delete, payment/checkout, password/email change, account deactivation, invitations/emails to real people, or
   anything irreversible unless the user explicitly asked. Reject the rest with `reject_held_request`.
4. Logout is blocked by the tool; don't try to log out or change the session.
5. Be polite: no loops of identical requests, at most ~20 requests per resource family when following ids.

## Procedure

1. `session_status`; then `start_session` **with no arguments**: target, scope hosts and roles are the ones the user
   saved in the MythCrawl console (/ui) — do not pass `target_url` / `roles` unless the user explicitly asks for a
   different target or a subset of roles. Read `target` and `scope_hosts` from the result and stay inside them. If a session
   is already active it is reused — never pass `restart=true` unless the user asked to start over (other workers may
   be using it). If a role is not authenticated, report the message for that role and continue with the others.
   In a multi-worker task, take one role (or one gap list) per worker instead of all doing the same role.
2. `auto_crawl()` once (no arguments: every role, in parallel). Read per role `verify` counts and
   `needs_real_id`. Do NOT repeat by hand what it already did: every GET of the map and of other roles has been
   sent for every role (rule 3 below is already covered by it).
3. Roles in privilege order (highest first). For each role:
   1. (sweep already done by `auto_crawl`)
   2. `get_gaps(role)` and work the queue:
      - **flagged_by_algorithm** (forms that did not submit, skipped buttons): `navigate(page_url)` →
        `page_snapshot` → open the dialog/tab if needed (`click`) → `fill_form` with values that satisfy the
        field's placeholder example, pattern, type and label (e.g. placeholder `VD: SALE-2026` → `SALE-2026`).
        If `new_requests` is empty, `page_snapshot` again, read the validation message, adjust, retry (max 3).
      - **unopened_routes**: `navigate` to each, `page_snapshot`, click the main actions (tabs, filters, detail).
      - **map_only_endpoints**:
        - GET without parameters → already sent by `auto_crawl`; only retry if it needs query parameters.
        - Path with `{id}` listed in `needs_real_id` → find a real id first (open the UI list, earlier responses), then GET with it.
        - Non-GET → prefer reaching it through the UI; otherwise build the body from what the JS/OpenAPI shows
          and `http_request` it (it will be held) — then decide per rule 3.
      - **held_pending**: decide send or reject per rule 3.
   3. **Follow API chains**: whenever a response contains ids, `*_id`, `href`, `links`, `next`, nested resource
      names → call the related GET endpoints (detail, children, next page). New endpoints matter; repeated ones don't.
   4. Repeat `get_gaps` until nothing actionable is left or two passes add no new endpoint (`list_endpoints` count).
4. Cross-role GET checks (lower role trying what a higher role reached) are done by `auto_crawl`; after you found
   new GET endpoints yourself, call `auto_crawl(sweep=false)` to verify them for every role in one call.
5. If Burp MCP is connected, `get_proxy_http_history_regex` with `X-Role-Tag: <role>` to confirm Burp recorded the
   traffic; mention any gap.
6. `get_report()`.

## Final answer (in the user's language)

- Per role: authentication result, live endpoints, map coverage %, notable new APIs you found beyond the sweep.
- Held writes: sent (with reasons) / rejected.
- Tag audit result (must be PASS) and the Excel path.
- What remains uncovered and why (from the last `get_gaps`).
