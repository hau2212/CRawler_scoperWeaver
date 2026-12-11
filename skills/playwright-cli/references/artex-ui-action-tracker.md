# Managed UI action observation (V6.4.4A)

Use only when `record_ui_action` is available, for authorized managed-crawl tasks.
`--origin` is the task's registered target origin (any port, HTTP or HTTPS, no path).
This helper observes one action, not a crawler or a verified correlation tool.
It is optional for click and navigation. Keep existing managed proxy/browser
initialization and restrictions. Never use it to repeat an action already done.

1. Inspect the assigned browser and choose an approved, non-destructive action.
2. Call `record_ui_action` with its actual business label and observed path.
3. In the same assigned worker Bash environment and work directory, after
   applying the managed browser runtime configuration, run the generator with
   the returned action ID and registered target origin. Example (replace
   placeholders with actual values, not credentials):

   ```bash
   python3 /app/skills/playwright-cli/references/artex-ui-action-tracker.py \
     --action-id "$ACTION_ID" --origin "$APPROVED_ORIGIN" \
     --type click --role button --name 'View Detail'
   playwright-cli -s="$ARTEX_CRAWL_SESSION" run-code --filename="ui-action-$ACTION_ID.js"
   ```

   For navigation use `--type navigate --path /products` instead of role/name.
   The browser must already be open in the assigned namespace. Never switch
   browser sessions or proxy settings. Use only the actual accessible name.
   If the action is unsupported or the observation fails, do not retry blindly;
   report unknown correlation. Other safe authorized UI actions may still use
   the existing workflow. No credentials, tokens or typed input values in labels.

4. The returned object is an **unverified browser observation**, not a traffic
   ownership proof. It tracks only requests emitted by the selected page during
   a bounded action and 750 ms observation window. Polling, redirects, async
   traffic, shared paths and concurrent actions may confound attribution.
   No request headers, query values, response bodies or input values are collected
   by the helper; URL paths can themselves contain sensitive data. Keep output
   in the private task workspace and do not export sensitive paths. The helper
   does not enforce network scope; the existing managed proxy and authorization
   restrictions still apply. It does not persist server-side evidence, and agent
   writable files or tool output must never be trusted as verified evidence.
