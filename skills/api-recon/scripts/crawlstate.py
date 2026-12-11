#!/usr/bin/env python3
"""crawlstate.py - state ledger for the api-recon skill (ui-api-crawler v2.9, ScopeWeaver).

The agent (LLM) makes every judgement call: how to fill a form, why a button is
disabled, whether a flow needs data from another flow, whether the session is
gone. This script only keeps the books so the crawl algorithm is applied
exactly and nothing is forgotten:

  * the BFS queue / DFS stack of actions to try (algorithm, issue 1)
  * state signatures, template and sibling de-duplication (issue 1)
  * waiting / blocked actions, data producers, wake-ups (issue 6)
  * the terminal queue: logout & co. always last (issue 5)
  * failed_flows.jsonl and the end-of-run reports (issue 4)
  * captured APIs, normalised to METHOD + path template

Standard library only. All state lives in <OUT>/state.json (file-locked).
Run `python3 crawlstate.py <command> --help` for each command.
"""
import argparse
import difflib
import fcntl
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager, redirect_stdout
import io
from datetime import datetime, timezone
from urllib.parse import urlsplit, urljoin, unquote_plus

VERSION = "2.10"

# --------------------------------------------------------------------------
# Keyword rules (English + Vietnamese). Matched against the accessible name.
# --------------------------------------------------------------------------
TERMINAL_RE = re.compile(
    r"\b(log ?out|sign ?out|đăng xuất|thoát tài khoản|change password|đổi mật khẩu|"
    r"reset password|đặt lại mật khẩu|delete (my )?account|xo[áa] tài khoản|"
    r"deactivate|vô hiệu hóa tài khoản|close (my )?account|revoke|"
    r"log ?out (of )?all|sign ?out everywhere|đăng xuất khỏi tất cả)\b", re.I)
OPENS_PAGE_RE = re.compile(r"^(go to|open|show|view|navigate to|đi tới|mở)\b", re.I)
LOGIN_SUBMIT_RE = re.compile(r"\b(log ?in|sign ?in|đăng nhập)\b", re.I)
SIGNUP_RE = re.compile(r"\b(sign ?up|register|create (an )?account|đăng ký|tạo tài khoản)\b", re.I)
LOGOUT_RE = re.compile(r"\b(log ?out|sign ?out|đăng xuất|thoát tài khoản)\b", re.I)
PASSWORD_RE = re.compile(r"\b(change password|đổi mật khẩu|reset password|đặt lại mật khẩu)\b", re.I)
ACCOUNT_KILL_RE = re.compile(r"\b(delete (my )?account|xo[áa] tài khoản|deactivate|vô hiệu hóa tài khoản|close (my )?account)\b", re.I)
DESTRUCTIVE_RE = re.compile(
    r"\b(delete|remove|xo[áa]|h[uủ]y|huỷ|cancel order|clear|empty (the )?(basket|cart)|"
    r"trash|discard|wipe|purge|làm trống)\b", re.I)
# edits of existing records (issue 3: only allowed on data this run created)
MODIFY_RE = re.compile(
    r"\b(edit|update|modify|save changes|rename|chỉnh sửa|sửa|cập nhật|lưu thay đổi|đổi tên|"
    r"set as default|make default|đặt (làm )?mặc định|archive|lưu trữ|approve|reject|duyệt|từ chối|"
    r"mark as|đánh dấu|move to|di chuyển|assign|gán|set username|set name)\b|^set\s", re.I)
# bulk operations: never executed (cannot guarantee they only touch our data)
BULK_RE = re.compile(
    r"\b(all|selected|everything|tất cả|toàn bộ|đã chọn|bulk|hàng loạt)\b|"
    r"empty (the )?(basket|cart|trash)|làm trống|clear (the )?(list|history|basket|cart)", re.I)
PAGINATION_RE = re.compile(
    r"^(next|previous|prev|first|last)( page)?$|^(trang )?(sau|trước|tiếp|đầu|cuối)$|"
    r"^[«»‹›<>]+$|^\d{1,3}$|items per page|số mục", re.I)
LOW_VALUE_RE = re.compile(
    r"\b(language|ngôn ngữ|dark mode|light mode|theme|giao diện|share|chia sẻ|print|in trang|"
    r"facebook|twitter|linkedin|github|youtube|reddit|slack|mastodon|instagram)\b", re.I)
FLOW_RE = re.compile(
    r"\b(checkout|check out|proceed|place (your )?order|pay|payment|buy now|"
    r"thanh toán|đặt hàng|mua ngay|continue|next|tiếp tục|tiếp theo|"
    r"register|sign ?up|đăng ký|create (an )?account|tạo tài khoản|complete|hoàn tất)\b", re.I)
SUBMIT_RE = re.compile(
    r"\b(submit|save|send|gửi|lưu|log ?in|sign ?in|đăng nhập|create|add|thêm|update|cập nhật|"
    r"confirm|xác nhận|apply|áp dụng|search|tìm|ok|post|đăng|redeem|change|đổi|upload|tải lên)\b", re.I)
SEARCH_RE = re.compile(r"\b(search|tìm|find|query)\b", re.I)

# Default producers: data a flow may need -> pattern of actions that create it.
SEED_PRODUCERS = {
    "basket_item": r"add to (basket|cart)|thêm vào giỏ|cho vào giỏ|add to bag",
    "address": r"add (a )?new address|add address|thêm địa chỉ",
    "payment_card": r"add (a )?new card|add (a )?card|thêm thẻ",
    "wishlist_item": r"add to wish ?list|yêu thích",
    "review": r"write (a )?review|add (a )?review|viết đánh giá",
    "file_upload": r"upload|tải lên",
}

INTERACTIVE_ROLES = {
    "button", "link", "menuitem", "menuitemcheckbox", "menuitemradio", "tab",
    "treeitem", "switch", "checkbox", "radio", "combobox", "searchbox",
    "textbox", "spinbutton", "slider", "option",
}
FIELD_ROLES = {"textbox", "searchbox", "combobox", "spinbutton", "slider",
               "checkbox", "radio", "switch"}
NAMED_ROLES = {"button", "tab", "menuitem", "menuitemcheckbox", "menuitemradio",
               "checkbox", "radio", "combobox", "textbox", "searchbox",
               "switch", "spinbutton", "slider", "treeitem"}
CHROME_ROLES = {"banner", "navigation", "contentinfo", "complementary"}
# roles whose repeated instances on one screen are usually tiles/rows of the same kind
SIBLING_ROLES = {"clickable", "link", "option", "treeitem", "row", "gridcell", "listitem"}

STATIC_EXT_RE = re.compile(
    r"\.(js|mjs|css|png|jpe?g|gif|svg|ico|woff2?|ttf|eot|map|webp|avif|mp4|webm|mp3|wav)(\?|$)", re.I)
# Front-end asset folders (GET only): translation files, uploaded images without an
# extension, framework bundles. Not APIs, only noise in the inventory.
STATIC_DIR_RE = re.compile(
    r"^/(assets|static|_next/static|build|dist|fonts|images|img|media|i18n|locales|webjars)/", re.I)
# Realtime transport handshakes/polling (socket.io, SockJS, dev-server HMR): not APIs.
TRANSPORT_RE = re.compile(r"^/(socket\.io|sockjs(-node)?|__webpack_hmr|_next/webpack-hmr)(/|$)", re.I)


def is_static(path, method="GET"):
    return bool(STATIC_EXT_RE.search(path) or TRANSPORT_RE.match(path)
                or (method in ("GET", "HEAD") and STATIC_DIR_RE.match(path)))

REASONS = {
    # category: failed
    "validation_failed": "failed", "restore_failed": "failed",
    "element_not_found": "failed", "session_lost": "failed",
    "server_error": "failed", "timeout": "failed",
    "unmet_precondition": "failed", "inactive_unknown": "failed",
    "dependency_cycle": "failed", "unexpected_navigation": "failed",
    "no_verdict": "failed", "no_request": "failed", "anon_login_skipped": "skipped",
    # category: blocked
    "blocked_captcha": "blocked", "blocked_mfa": "blocked",
    # category: skipped (policy, not an error)
    "skipped_session_terminating": "skipped", "terminal_not_allowed": "skipped",
    "skipped_destructive": "skipped", "out_of_scope": "skipped",
    "max_depth": "skipped", "budget_exhausted": "skipped",
    "skipped_not_owned": "skipped", "skipped_bulk": "skipped",
    "skipped_write_policy": "skipped",  # ARTEX managed crawl, proxy write_policy=read_only
    "hidden_by_role": "finding",
    # category: violation (must never happen; the run stops writing when it does)
    "ownership_violation": "violation",
}

GUARD_PROBE = "/__swtest_guard_probe"

ID_SEG_RE = [
    re.compile(r"^\d+$"),
    re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I),
    re.compile(r"^[0-9a-f]{16,}$", re.I),
    re.compile(r"^[A-Za-z0-9_\-]{20,}$"),
    re.compile(r"^[^@/]+@[^@/]+\.[a-z]{2,}$", re.I),
]


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def die(msg, code=2):
    print("ERROR " + msg)
    sys.exit(code)


# --------------------------------------------------------------------------
# URL helpers
# --------------------------------------------------------------------------
def tpl_segment(seg):
    if not seg:
        return seg
    for r in ID_SEG_RE:
        if r.match(seg):
            # keep short pure-alpha words like "search" safe from the 20+ rule
            if r.pattern.startswith("^[A-Za-z0-9_") and not re.search(r"\d", seg):
                return seg
            return "{id}"
    return seg


def path_template(path):
    return "/".join(tpl_segment(s) for s in path.split("/"))


def url_parts(url):
    p = urlsplit(url)
    return p.scheme, p.netloc.lower(), p.path or "/", p.query, p.fragment


def url_norm(url):
    """Address of a screen, used to decide if a URL change happened."""
    sch, host, path, query, frag = url_parts(url)
    q = "&".join(sorted(query.split("&"))) if query else ""
    return f"{host}{path}" + (f"?{q}" if q else "") + (f"#{frag}" if frag else "")


def url_tpl(url):
    """Address template: ids replaced, query values dropped (fragment routes kept)."""
    sch, host, path, query, frag = url_parts(url)
    qn = ",".join(sorted({kv.split("=")[0] for kv in query.split("&") if kv})) if query else ""
    f = ""
    if frag:
        fp, _, fq = frag.partition("?")
        f = "#" + path_template(fp)
        if fq:
            f += "?" + ",".join(sorted({kv.split("=")[0] for kv in fq.split("&") if kv}))
    return f"{path_template(path)}" + (f"?{qn}" if qn else "") + f


DEFAULT_PORTS = ("80", "443")
# A ledger written by another worker session within this many seconds is busy.
DRIVER_IDLE_SECS = int(os.environ.get("CRAWL_DRIVER_IDLE_SECS", "240"))


def _host_port(value):
    """'Host:443' -> ('host', '443'); 'host' -> ('host', ''). Bracketed IPv6 kept whole."""
    value = value.lower().strip()
    if value.startswith("["):
        h, _, rest = value.partition("]")
        return h + "]", rest[1:] if rest.startswith(":") else ""
    if value.count(":") == 1:
        h, _, p = value.partition(":")
        return h, p
    return value, ""


def host_in_scope(host, scope):
    """True when the URL host[:port] is covered by a SCOPE entry. An entry without a
    port covers every port; an entry with the scheme's default port (80/443) also
    covers the URL that leaves the port out (https://h/ is in scope 'h:443')."""
    hh, hp = _host_port(host)
    for s in scope:
        s = s.lower().strip()
        if not s:
            continue
        sh, sp = _host_port(s)
        if sh.startswith("*."):
            if not (hh.endswith(sh[1:]) or hh == sh[2:]):
                continue
        elif hh != sh:
            continue
        if not sp or sp == hp or (not hp and sp in DEFAULT_PORTS):
            return True
    return False


def api_key(method, url):
    sch, host, path, query, frag = url_parts(url)
    tp = path_template(path)
    qn = ",".join(sorted({kv.split("=")[0] for kv in query.split("&") if kv})) if query else ""
    return f"{method.upper()} {tp}" + (f"?{qn}" if qn else ""), tp


def norm_name(name):
    n = (name or "").lower().strip()
    n = re.sub(r"\d+([.,]\d+)?", "#", n)
    n = re.sub(r"\s+", " ", n)
    return n[:60]


# --------------------------------------------------------------------------
# Snapshot parsing (Playwright aria snapshot YAML, as written by playwright-cli)
# --------------------------------------------------------------------------
LINE_RE = re.compile(r"^(?P<indent>\s*)-\s+(?P<body>.*)$")
HEAD_RE = re.compile(r'^(?P<role>[a-zA-Z][\w-]*)(?:\s+"(?P<name>(?:[^"\\]|\\.)*)")?(?P<rest>.*)$')
REF_RE = re.compile(r"\[ref=([a-z0-9]+)\]")
BOX_RE = re.compile(r"box[=:]\s*\[?\s*(-?[\d.]+)[,\s]+(-?[\d.]+)[,\s]+(-?[\d.]+)[,\s]+(-?[\d.]+)")


def parse_snapshot(text):
    elements, stack, last_link = [], [], None
    order = 0
    for raw in text.splitlines():
        m = LINE_RE.match(raw)
        if not m:
            continue
        indent = len(m.group("indent").replace("\t", "  "))
        body = m.group("body").rstrip()
        if body.startswith("'"):
            # YAML single-quoted line (names containing '#', ':' ...): 'role "name" [ref=e1]':
            q = re.match(r"^'((?:[^']|'')*)'(.*)$", body)
            if q:
                body = q.group(1).replace("''", "'") + q.group(2)
        if body.startswith("/url:"):
            if last_link is not None and indent > last_link["_indent"]:
                last_link["url"] = body[5:].strip().strip('"')
            continue
        if body.startswith("/"):
            continue
        hm = HEAD_RE.match(body)
        if not hm:
            continue
        role = hm.group("role")
        name = (hm.group("name") or "").replace('\\"', '"').replace("\\\\", "\\")
        rest = hm.group("rest") or ""
        while stack and stack[-1][0] >= indent:
            stack.pop()
        ancestors = [r for _, r in stack]
        refm = REF_RE.search(rest)
        clickable = "cursor=pointer" in rest
        if refm and (role in INTERACTIVE_ROLES or clickable):
            boxm = BOX_RE.search(rest)
            valm = re.search(r"\]\s*:\s*(.+)$", rest)
            el = {
                "value": (valm.group(1).strip().strip('"').strip("'") if valm else ""),
                "role": role if role in INTERACTIVE_ROLES else "clickable",
                "name": name, "ref": refm.group(1), "order": order,
                "disabled": "[disabled" in rest,
                "expanded": "[expanded" in rest,
                "checked": "[checked" in rest,
                "region": "chrome" if any(a in CHROME_ROLES for a in ancestors) else
                          ("dialog" if any(a in ("dialog", "alertdialog") for a in ancestors) else "main"),
                "box": [float(x) for x in boxm.groups()] if boxm else None,
                "_indent": indent,
            }
            order += 1
            elements.append(el)
            if role == "link":
                last_link = el
        stack.append((indent, role))
    if elements and all(e["box"] for e in elements):
        elements.sort(key=lambda e: (round(e["box"][1] / 12.0), e["box"][0], e["order"]))
    for i, e in enumerate(elements):
        e["pos"] = i
    # occurrence index of (role, name) on this screen -> used to relocate later
    seen = {}
    for e in elements:
        k = (e["role"], e["name"])
        e["nth"] = seen.get(k, 0)
        seen[k] = e["nth"] + 1
    return elements


# action verb of a control: two links to the same URL template that do different things
# ("Add to favorites" / "Remove") must not be merged as duplicates
VERB_RE = re.compile(
    r"\b(add|remove|delete|edit|follow|unfollow|like|unlike|subscribe|unsubscribe|enable|disable|approve|"
    r"reject|accept|decline|cancel|archive|restore|block|unblock|join|leave|vote|report|share|download|"
    r"thêm|xo[áa]|bỏ|sửa|hủy|huỷ)\b", re.I)


def verb_class(name):
    m = VERB_RE.search(name or "")
    return m.group(1).lower() if m else ""


def token(el, base_url):
    r = el["role"]
    if r == "link":
        u = el.get("url") or ""
        try:
            u = url_tpl(urljoin(base_url, u)) if u else norm_name(el["name"])
        except Exception:
            u = norm_name(el["name"])
        v = verb_class(el.get("name"))
        return f"link|{u}|{v}" if v and el.get("url") else f"link|{u}"
    if r in NAMED_ROLES:
        return f"{r}|{norm_name(el['name'])}"
    return r


def jaccard(a, b):
    a, b = set(a), set(b)
    if not a and not b:
        return 1.0
    return len(a & b) / max(1, len(a | b))


# --------------------------------------------------------------------------
# State store
# --------------------------------------------------------------------------
class Store:
    def __init__(self, out):
        self.out = os.path.abspath(out)
        self.path = os.path.join(self.out, "state.json")
        self.d = None

    @contextmanager
    def locked(self, write=True):
        os.makedirs(self.out, exist_ok=True)
        lock = open(os.path.join(self.out, ".lock"), "w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            if not os.path.exists(self.path):
                die(f"no state at {self.path}; run `init` first")
            with open(self.path) as f:
                self.d = json.load(f)
            # ARTEX managed crawl: every worker intent gets its own browser session name
            # (ARTEX_CRAWL_SESSION = <session>-<worker>). Follow it so a ledger started by
            # an earlier intent keeps driving the browser of the current one.
            live = os.environ.get("ARTEX_CRAWL_SESSION")
            meta = self.d.get("meta", {})
            if write and live and meta.get("session") != live:
                # One driver per ledger. ARTEX may run several workers of one task at
                # once (each with its own browser session); only the one that wrote
                # last keeps the ledger until it has been idle for DRIVER_IDLE_SECS.
                idle = time.time() - float(meta.get("session_ts") or 0)
                if meta.get("phase") != "done" and idle < DRIVER_IDLE_SECS:
                    die(f"LEDGER BUSY: worker session {meta.get('session')} drove this ledger "
                        f"{int(idle)}s ago. Another worker is already crawling this account: do NOT "
                        f"open, use or close any browser and do not call the ledger again. End this "
                        f"intent now and report: api-recon already running in {meta.get('session')}.")
                meta.setdefault("sessions_seen", []).append(meta.get("session"))
                meta["session"] = live
            if write and live:
                meta["session_ts"] = time.time()
            yield self
            if write:
                tmp = self.path + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(self.d, f, ensure_ascii=False, indent=1)
                os.replace(tmp, self.path)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()

    # ---- helpers -----------------------------------------------------
    @property
    def m(self):
        return self.d["meta"]

    def nid(self, prefix):
        self.d["seq"][prefix] = self.d["seq"].get(prefix, 0) + 1
        return f"{prefix}{self.d['seq'][prefix]}"

    def append(self, fname, obj):
        with open(os.path.join(self.out, fname), "a") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    def event(self, kind, **kw):
        self.append("events.jsonl", {"ts": now(), "role": self.m["role"], "event": kind, **kw})

    def progress(self):
        self.d["counters"]["progress"] = self.d["counters"].get("progress", 0) + 1

    def click_path(self, sid, limit=12):
        labels, cur, guard = [], sid, 0
        while cur and guard < 50:
            st = self.d["states"].get(cur)
            if not st or not st.get("parent_action"):
                break
            a = self.d["actions"][st["parent_action"]]
            labels.append(f"{a['role']}:{a['name'][:40]}")
            cur, guard = a["state"], guard + 1
        return list(reversed(labels))[-limit:]

    def log_issue(self, aid, reason, detail="", **extra):
        a = self.d["actions"].get(aid, {})
        st = self.d["states"].get(a.get("state"), {})
        rec = {
            "ts": now(), "run_id": self.m["run_id"], "role": self.m["role"],
            "action": aid, "state": a.get("state"), "url": st.get("url"),
            "flow": a.get("flow"), "depth": a.get("depth"),
            "label": f"{a.get('role')}:{a.get('name')}",
            "click_path": self.click_path(a.get("state")) if a else [],
            "reason": reason, "category": REASONS.get(reason, "failed"),
            "detail": detail, "needs": a.get("needs", []), "retries": a.get("retries", 0),
        }
        rec.update({k: v for k, v in extra.items() if v not in (None, "")})
        self.append("failed_flows.jsonl", rec)

    def remove_everywhere(self, aid):
        for lst in ("queue", "stack", "low", "waiting", "late", "terminal"):
            if aid in self.d[lst]:
                self.d[lst] = [x for x in self.d[lst] if x != aid]


def save_new(path, d):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------
# Action classification & registration
# --------------------------------------------------------------------------
def classify(el, has_fields, scope, base_url):
    name = el["name"] or ""
    if el["role"] == "link" and el.get("url"):
        full = urljoin(base_url, el["url"])
        sch, host, *_ = url_parts(full)
        if sch in ("http", "https") and not host_in_scope(host, scope):
            return "out_of_scope"
        if sch in ("mailto", "tel", "javascript"):
            return "out_of_scope"
    if TERMINAL_RE.search(name) and not (OPENS_PAGE_RE.match(name.strip()) and not LOGOUT_RE.search(name)):
        return "terminal"
    destructive, modify = bool(DESTRUCTIVE_RE.search(name)), bool(MODIFY_RE.search(name))
    if (destructive or modify) and BULK_RE.search(name):
        return "bulk"
    if destructive:
        return "destructive"
    if modify and el["role"] == "link" and el.get("url") and not el["url"].startswith("javascript"):
        full = urljoin(base_url, el["url"])
        if not DESTR_PATH_RE.search(urlsplit(full).path):
            return "nav"            # opens the edit page (GET); its Save button is the modify action
    if modify:
        return "modify"
    nm = name.strip()
    # "Next"/"Continue" inside a form is a wizard step, not pagination
    if PAGINATION_RE.search(nm) and not (has_fields and FLOW_RE.search(nm) and "page" not in nm.lower()):
        return "paginate"
    if LOW_VALUE_RE.search(name):
        return "low"
    # inside a form, dropdowns and toggles are fields to fill, not actions
    if el["role"] in ("combobox", "checkbox", "radio", "switch") and has_fields and el["region"] != "chrome":
        return "field"
    if el["role"] == "combobox":
        return "select"
    if el["role"] in ("checkbox", "radio", "switch"):
        return "toggle"
    if el["role"] in ("searchbox",) or (el["role"] == "textbox" and SEARCH_RE.search(name)):
        return "search"
    if el["role"] in FIELD_ROLES:
        return "field"
    if FLOW_RE.search(name) and not MENU_RE.search(name) and not OPENS_PAGE_RE.match(name.strip()):
        return "flow"           # "Show Orders and Payment Menu" / "Go to payment page" only open things
    if has_fields and SUBMIT_RE.search(name):
        return "submit"
    if el["role"] == "link":
        return "nav"
    return "click"


def same_url_lineage(S, sid):
    """The state and its ancestors that share its URL (modal / menu / expanded panel chain)."""
    d = S.d
    out, cur, guard = [], d["states"].get(sid), 0
    while cur and guard < 15:
        out.append(cur)
        pa = cur.get("parent_action")
        if not pa:
            break
        nxt = d["states"][d["actions"][pa]["state"]]
        if nxt["url_norm"] != cur["url_norm"]:
            break
        cur, guard = nxt, guard + 1
    return out


RECURRING_KINDS = ("nav", "click", "low", "flow", "terminal")
MENU_RE = re.compile(r"\b(menu|sidenav|sidebar|navigation|toolbar)\b", re.I)


def purge_recurring(S, rkey, keep):
    """A control just turned out to be page chrome: its pending copies on other screens are duplicates."""
    d = S.d
    role, nm = rkey.split("|", 1)
    n = 0
    for x, b in d["actions"].items():
        if x == keep or b["status"] not in ("pending", "deferred_terminal", "deferred_late"):
            continue
        if b["role"] == role and norm_name(b["name"] or "") == nm:
            S.remove_everywhere(x)
            b["status"] = "dup"; b["reason"] = keep; b["chrome"] = True
            n += 1
    if n:
        S.event("chrome_learned", control=rkey, purged=n)


def register_actions(S, sid, elements, base_url, from_action=None, force_stack=False):
    d, m = S.d, S.m
    st = d["states"][sid]
    depth = st["depth"] + 1
    # controls already owned by a parent screen with the same URL (a modal or an
    # expanded panel opened on top of it) are not registered twice
    inherited = set()
    if from_action:
        ps = d["states"][d["actions"][from_action]["state"]]
        if ps["url_norm"] == st["url_norm"]:
            for anc in same_url_lineage(S, ps["id"]):
                for x in anc["actions"]:
                    b = d["actions"][x]
                    inherited.add(b["token"] + "|" + b["region"])
    # a "form" is present only if the main content/dialog has fields (header search ignored)
    has_fields = any(e["role"] in FIELD_ROLES and e["role"] not in ("checkbox", "radio", "switch", "searchbox")
                     and e["region"] != "chrome" and not SEARCH_RE.search(e["name"] or "")
                     for e in elements)
    # an EDIT form of an existing record: fields mostly pre-filled, or the URL carries an id
    text_fields = [e for e in elements if e["role"] in ("textbox", "spinbutton") and e["region"] != "chrome"
                   and not SEARCH_RE.search(e["name"] or "")]
    prefilled = [e for e in text_fields if e.get("value")]
    sch, _, upath, _, ufrag = url_parts(base_url)
    url_has_id = any(tpl_segment(s) == "{id}" for s in (upath + "/" + ufrag.split("?")[0]).split("/") if s)
    edit_form = bool(text_fields) and (len(prefilled) / len(text_fields) >= 0.5 or (url_has_id and prefilled))
    flow = st.get("flow")
    in_flow = bool(flow) and m["strategy"] in ("bfs_dfs", "dfs")
    in_late = m["phase"] in ("late",)
    sib_count, created, to_stack = {}, [], []
    stats = {"new": 0, "disabled": 0, "terminal": 0, "destructive": 0, "dup": 0,
             "sibling": 0, "out_of_scope": 0, "low": 0, "field": 0, "max_depth": 0}
    for el in elements:
        kind = classify(el, has_fields, m["scope"], base_url)
        if kind == "submit" and edit_form:
            kind = "modify"
        if kind == "field":
            stats["field"] += 1
            continue
        tok = token(el, base_url)
        if el["region"] != "dialog" and (tok + "|" + el["region"]) in inherited:
            stats["dup"] += 1
            continue
        aid = S.nid("A")
        a = {
            "id": aid, "state": sid, "role": el["role"], "name": el["name"],
            "nth": el["nth"], "url": el.get("url"), "region": el["region"],
            "pos": el["pos"], "kind": kind, "depth": depth, "status": "pending",
            "reason": "", "needs": [], "retries": 0, "sd": 0, "flow": flow,
            "disabled": el["disabled"], "hidden": False, "new_apis": 0,
            "result": None, "token": tok, "created": now(),
        }
        d["actions"][aid] = a
        st["actions"].append(aid)
        created.append(aid)
        stats["new"] += 1
        # ---- filters ------------------------------------------------
        if kind == "out_of_scope":
            a["status"] = "skipped"; a["reason"] = "out_of_scope"; stats["out_of_scope"] += 1
            continue
        # page chrome learned from repetition: the same control (role + name) seen on screens of
        # 3+ different URL templates is a toolbar/menu item (SPAs often have no banner landmark)
        nm_ = el["name"] or ""
        wizard = bool(FLOW_RE.search(nm_)) and not (OPENS_PAGE_RE.match(nm_.strip()) or MENU_RE.search(nm_))
        boxed = bool(el.get("box"))
        if el["role"] != "link" and el["region"] != "chrome" and nm_ and not flow and not wizard and \
                (kind in RECURRING_KINDS or (kind == "submit" and boxed)) and (boxed or not has_fields):
            rkey = el["role"] + "|" + norm_name(nm_)
            rec = d.setdefault("recurring", {}).setdefault(rkey, {"tpls": [], "first": aid, "box": el.get("box")})
            ut_cur = url_tpl(base_url)
            b0, b1 = rec.get("box"), el.get("box")
            same_place = not (b0 and b1) or (abs(b0[1] - b1[1]) <= 24 and abs(b0[0] - b1[0]) <= 60)
            if ut_cur not in rec["tpls"] and same_place:
                rec["tpls"].append(ut_cur)
            if len(rec["tpls"]) >= 3:
                a["chrome"] = True
                first = d["actions"].get(rec["first"])
                if first and first["id"] != aid:
                    first["chrome"] = True
                    a["status"] = "dup"; a["reason"] = rec["first"]; stats["dup"] += 1
                    if len(rec["tpls"]) == 3:
                        purge_recurring(S, rkey, rec["first"])
                    continue
        # global de-dup of page chrome (header / nav / footer) and of links
        gkey = None
        if el["region"] == "chrome":
            gkey = "chrome|" + tok
        elif el["role"] == "link":
            gkey = tok
        if gkey:
            if gkey in d["global_seen"]:
                a["status"] = "dup"; a["reason"] = d["global_seen"][gkey]; stats["dup"] += 1
                continue
            d["global_seen"][gkey] = aid
        # sibling de-dup on the same screen (product grids, table rows, page numbers);
        # also one representative per edit/delete control: `owncheck --pick` chooses the row at run time
        skey = (kind, tok if el["role"] == "link" else (el["role"], norm_name(el["name"])))
        skey = json.dumps(skey)
        sib_count[skey] = sib_count.get(skey, 0) + 1
        if sib_count[skey] > m["limits"]["sibling_keep"]:
            a["status"] = "sibling"; stats["sibling"] += 1
            continue
        if kind == "terminal":
            a["status"] = "deferred_terminal"; d["terminal"].append(aid); stats["terminal"] += 1
            S.log_issue(aid, "skipped_session_terminating", "deferred to terminal phase")
            continue
        free = m["destructive"] == "free"
        if kind == "bulk" and free:
            # free mode: bulk actions run at the very end of the late phase (they may wipe data)
            if in_late and force_stack:
                to_stack.append(aid)
            else:
                a["status"] = "deferred_late"; d["late"].append(aid)
            continue
        if kind == "bulk":
            a["status"] = "skipped"; a["reason"] = "skipped_bulk"
            S.log_issue(aid, "skipped_bulk", "bulk delete/update is never executed (cannot limit it to our data)")
            continue
        if kind in ("destructive", "modify") and not (free and kind == "modify"):
            mode = m["destructive"]
            stats["destructive"] += 1
            if mode == "skip":
                a["status"] = "skipped"; a["reason"] = "skipped_destructive"
                S.log_issue(aid, "skipped_destructive", f"{kind} control; destructive mode = skip")
                continue
            if in_late and force_stack:
                # inside a write context of the late phase (edit form, confirm dialog): go deep now
                to_stack.append(aid)
                continue
            if mode in ("late", "free"):
                a["status"] = "deferred_late"; d["late"].append(aid)
                continue
        if depth > m["limits"]["max_depth"]:
            a["status"] = "skipped"; a["reason"] = "max_depth"; stats["max_depth"] += 1
            continue
        if el["disabled"]:
            stats["disabled"] += 1
        if kind == "low":
            d["low"].append(aid); stats["low"] += 1
            continue
        if (in_flow or force_stack) and el["region"] != "chrome":
            to_stack.append(aid)
        elif m["strategy"] == "dfs":
            to_stack.append(aid)
        else:
            d["queue"].append(aid)
    # push in reverse so the top-left element is popped first (DFS order)
    for aid in reversed(to_stack):
        d["stack"].append(aid)
    if stats["max_depth"]:
        S.event("max_depth_skipped", state=sid, count=stats["max_depth"])
    return created, stats


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------
def cmd_init(args):
    out = os.path.abspath(args.out)
    path = os.path.join(out, "state.json")
    if os.path.exists(path) and not args.force:
        die(f"{path} exists (use --force to reset)")
    for sub in ("snaps", "req", "shots", "tmp"):
        os.makedirs(os.path.join(out, sub), exist_ok=True)
    if args.strategy == "best_first":
        print("NOTE best_first is reserved for a later experiment; using bfs_dfs")
        args.strategy = "bfs_dfs"
    d = {
        "version": VERSION,
        "meta": {
            "run_id": args.run_id or ("r" + datetime.now().strftime("%Y%m%d-%H%M%S")),
            "role": args.role, "rank": args.rank, "target": args.target,
            "scope": [s.strip() for s in args.scope.split(",") if s.strip()],
            "strategy": args.strategy, "destructive": args.destructive,
            "allow_password_change": args.allow_password_change,
            "anon_sweep": not args.no_anon_sweep,
            "session": args.session or os.environ.get("ARTEX_CRAWL_SESSION") or f"crawl-{args.role}",
            "session_ts": time.time() if os.environ.get("ARTEX_CRAWL_SESSION") else 0,
            "auth_marker": args.auth_marker, "login_url_re": args.login_url_re,
            "reference": os.path.abspath(args.reference) if args.reference else None,
            "settle": args.settle,
            "limits": {
                "max_depth": args.max_depth, "max_actions": args.max_actions,
                "anon_actions": args.anon_actions,
                "max_states": args.max_states, "stale_k": args.stale_k,
                "max_retries": args.max_retries, "max_subgoal_depth": args.max_subgoal_depth,
                "max_final_passes": args.max_final_passes, "sibling_keep": args.sibling_keep,
            },
            "phase": "crawl", "final_pass": 0, "created": now(),
        },
        "seq": {}, "states": {}, "actions": {}, "sigs": {},
        "queue": [], "stack": [], "low": [], "waiting": [], "late": [], "terminal": [],
        "active_flow": None, "at": None, "last_terminal": None,
        "resources": {}, "producers": {}, "global_seen": {}, "apis": {},
        "owned": [], "owned_ver": 0, "guard": {"status": "off", "mode": None},
        "counters": {"executed": 0, "progress": 0, "session_lost": 0, "relogin_ok": 0,
                     "budget_skipped": 0, "pass_progress_mark": 0},
    }
    notes = []
    if d["meta"].get("session"):
        ks = storage_keys(d["meta"]["session"]) or []
        d["meta"]["auth_storage"] = sorted({k for k in ks if AUTH_KEY_RE.search(k)})[:12]
        if args.auth_marker:
            snap = os.path.join(out, "snaps", "init.yaml")
            take_snapshot(d["meta"]["session"], snap)
            if os.path.exists(snap):
                els = parse_snapshot(open(snap, encoding="utf-8", errors="replace").read())
                vis = any(re.search(args.auth_marker, e["name"] or "", re.I) for e in els)
                d["meta"]["auth_marker_visible"] = vis
                if not vis:
                    notes.append("WARN auth marker is NOT visible on the logged-in page (inside a closed menu?). "
                                 "Session checks will use browser storage keys "
                                 f"{d['meta']['auth_storage'] or '(none found)'} instead. Prefer a marker that is "
                                 "always visible when logged in (e.g. an account/avatar button), then init --force.")
        if d["meta"]["auth_storage"]:
            notes.append(f"AUTH_STORAGE {','.join(d['meta']['auth_storage'])} (used when the marker is hidden)")
    notes.append("UPLOAD_FILES " + " ".join(upload_files()) + "  (give these to file pickers)")
    save_new(path, d)
    for fn in ("failed_flows.jsonl", "api_capture.jsonl", "events.jsonl"):
        open(os.path.join(out, fn), "a").close()
    print(f"OK init {out} role={args.role} session={d['meta']['session']} strategy={args.strategy}")
    for n_ in notes:
        print(n_)


def learn_siblings(S, a, reached):
    """Two tiles of the same kind on one screen lead to the same screen type:
    skip the remaining tiles of that kind (product grids, table rows...)."""
    d = S.d

    def same_kind(b):
        return (b["id"] != a["id"] and b["state"] == a["state"] and b["role"] == a["role"]
                and b["kind"] == a["kind"] and b["region"] == a["region"])

    pa = reached.get("parent_action")
    first = d["actions"].get(pa) if pa else None
    if not (first and same_kind(first)):
        # the screen was first reached by another kind of control (a "more info" button):
        # look for an earlier tile of THIS kind that already led to the same screen
        rid = reached["id"]
        first = next((b for b in d["actions"].values() if same_kind(b) and b.get("status") == "done"
                      and str(b.get("result") or "").split(":")[-1] == rid), None)
    if not first:
        return 0
    n = 0
    for lst in ("queue", "stack", "low"):
        keep = []
        for x in d[lst]:
            b = d["actions"][x]
            if (b["state"] == a["state"] and b["role"] == a["role"] and b["kind"] == a["kind"]
                    and b["region"] == a["region"] and b["status"] == "pending"):
                b["status"] = "sibling"; b["reason"] = f"same screen type as {reached['id']}"; n += 1
            else:
                keep.append(x)
        d[lst] = keep
    if n:
        S.event("siblings_learned", state=a["state"], el_role=a["role"], skipped=n)
    return n


def refresh_state(S, sid, url, elements):
    """Register controls that appeared on an already known screen (data changed:
    new rows, a non-empty basket, an opened panel...)."""
    d = S.d
    st = d["states"].get(sid)
    if not st or st.get("alias_of"):
        return 0
    known = set(st["tokens"])
    fresh = [e for e in elements if token(e, url) not in known]
    if not fresh:
        return 0
    pa = st.get("parent_action")
    parent_same_url = bool(pa) and d["states"][d["actions"][pa]["state"]]["url_norm"] == st["url_norm"]
    # also skip controls already registered on this very state (same token)
    mine = {d["actions"][x]["token"] for x in st["actions"]}
    fresh = [e for e in fresh if token(e, url) not in mine]
    if not fresh:
        return 0
    created, stats = register_actions(S, sid, fresh, url, pa if parent_same_url else None)
    st["tokens"] = sorted(known | {token(e, url) for e in elements})
    if created:
        S.event("state_refreshed", state=sid, new_actions=len(created))
    return len(created)


def observe_core(S, url, snapshot_path, from_action=None, title=""):
    """Register the screen in front of the browser. Returns (result, state_id, info)."""
    d, m = S.d, S.m
    with open(snapshot_path, encoding="utf-8", errors="replace") as f:
        elements = parse_snapshot(f.read())
    toks = sorted({token(e, url) for e in elements})
    ut = url_tpl(url)
    sig = hashlib.sha1((ut + "\n" + "\n".join(toks)).encode()).hexdigest()[:12]
    a = d["actions"].get(from_action) if from_action else None
    from_state = d["states"].get(a["state"]) if a else None
    info = {"elements": len(elements), "disabled": sum(1 for e in elements if e["disabled"])}

    def finish_action(result, sid):
        if not a:
            return
        a["result"] = f"{result}:{sid}" if sid else result
        if a["status"] in ("pending", "running"):
            a["status"] = "done"
        # a subgoal that only opened an already-known form: queue that form's submit
        # buttons right away so the missing data really gets created (issue 6)
        if a["kind"] == "subgoal" and result in ("SAME", "KNOWN", "TEMPLATE") and sid and not a.get("followed"):
            tsid = d["states"][sid].get("alias_of") or sid
            subs = [x for x in d["states"][tsid]["actions"]
                    if d["actions"][x]["kind"] == "submit"
                    and d["actions"][x]["status"] not in ("skipped", "deferred_terminal", "deferred_late", "dup")][:2]
            for x in reversed(subs):
                src = d["actions"][x]
                cid = S.nid("A")
                clone = {k: v for k, v in src.items() if k not in ("id", "status", "result", "new_apis", "retries")}
                clone.update({"id": cid, "kind": "subgoal", "status": "pending", "retries": 0,
                              "clone_of": x, "subgoal_for": a.get("subgoal_for"), "resource": a.get("resource"),
                              "sd": a.get("sd", 1), "needs": [], "new_apis": 0, "result": None,
                              "disabled": False, "followed": True, "created": now()})
                d["actions"][cid] = clone
                d["stack"].append(cid)
            a["followed"] = True
            if subs:
                S.event("subgoal_follow", action=a["id"], submits=subs)
        if a.get("new_apis", 0) == 0 and result in ("SAME", "KNOWN", "TEMPLATE"):
            fs = d["states"][a["state"]]
            fs["stale"] = fs.get("stale", 0) + 1
            if fs["stale"] >= m["limits"]["stale_k"] and not fs.get("demoted") and not fs.get("flow"):
                moved = [x for x in d["queue"] if d["actions"][x]["state"] == a["state"]]
                d["queue"] = [x for x in d["queue"] if x not in moved]
                d["low"].extend(moved)
                fs["demoted"] = True
                S.event("state_demoted_stale", state=a["state"], moved=len(moved))
        else:
            d["states"][a["state"]]["stale"] = 0
        if result == "NEW" or a.get("new_apis", 0) > 0:
            S.progress()

    # 1. nothing changed (controls that newly appeared in place are registered)
    if from_state and (sig == from_state["sig"] or
                       (ut == from_state["url_tpl"] and jaccard(toks, from_state["tokens"]) >= 0.95)):
        info["refreshed"] = refresh_state(S, a["state"], url, elements)
        finish_action("SAME", a["state"])
        d["at"] = a["state"]
        return "SAME", a["state"], info
    # 2. known screen
    if sig in d["sigs"]:
        sid = d["sigs"][sig]
        finish_action("KNOWN", sid)
        d["at"] = sid
        if a and a["role"] in SIBLING_ROLES:
            info["siblings_skipped"] = learn_siblings(S, a, d["states"][d["states"][sid].get("alias_of") or sid])
        return "KNOWN", sid, info
    # 3. same template as an expanded screen reached at ANOTHER address
    #    (e.g. /product/2 vs /product/1). An in-place change on the same URL
    #    (menu, modal, expanded panel) is never a template: it is a new layer.
    same_place = bool(from_state) and url_norm(url) == from_state["url_norm"]
    lineage = {s["id"] for s in same_url_lineage(S, from_state["id"])} if from_state else set()
    for osid, ost in ([] if same_place else d["states"].items()):
        if ost.get("alias_of") or not ost.get("expanded") or osid in lineage:
            continue
        if ost["url_tpl"] == ut and jaccard(toks, ost["tokens"]) >= 0.8:
            alias = S.nid("S")
            d["states"][alias] = {"id": alias, "alias_of": osid, "url": url, "url_norm": url_norm(url),
                                  "url_tpl": ut, "sig": sig, "tokens": toks,
                                  "parent_action": from_action, "depth": (from_state or {}).get("depth", 0) + 1,
                                  "actions": [], "anchor": True}
            d["sigs"][sig] = alias
            finish_action("TEMPLATE", alias)
            d["at"] = alias
            learned = learn_siblings(S, a, ost) if a and a["role"] in SIBLING_ROLES else 0
            return "TEMPLATE", alias, {**info, "alias_of": osid, "siblings_skipped": learned}
    # 4. new screen
    if len([s for s in d["states"].values() if not s.get("alias_of")]) >= m["limits"]["max_states"]:
        finish_action("CAPPED", None)
        S.event("max_states_reached", url=url)
        return "CAPPED", None, info
    sid = S.nid("S")
    parent_norm = from_state["url_norm"] if from_state else None
    flow = None
    if a:
        flow = a.get("flow") or (d["active_flow"]["name"] if d["active_flow"] else None)
        if not flow and a["kind"] == "flow" and m["strategy"] == "bfs_dfs" and not a.get("chrome") \
                and a["region"] != "chrome":
            flow = re.sub(r"[^a-z0-9]+", "_", a["name"].lower()).strip("_")[:24] or "flow"
            d["active_flow"] = {"name": flow, "root": a["id"], "base": len(d["stack"]), "started": now()}
            S.event("flow_start", flow=flow, action=a["id"])
    d["states"][sid] = {
        "id": sid, "url": url, "url_norm": url_norm(url), "url_tpl": ut, "sig": sig,
        "tokens": toks, "title": title, "parent_action": from_action,
        "depth": (1 if (a and (a.get("chrome") or a["region"] == "chrome")) else
                  (from_state["depth"] + 1) if from_state else 0),
        "anchor": (parent_norm is None) or (url_norm(url) != parent_norm),
        "flow": flow, "expanded": True, "actions": [], "stale": 0, "created": now(),
        # screens opened by an edit/delete control (edit form, confirm dialog) run under
        # the strict write guard and are explored immediately (issue 3)
        "write_ctx": bool(a and (a["kind"] in ("modify", "destructive") or
                                 (from_state or {}).get("write_ctx"))),
    }
    d["sigs"][sig] = sid
    finish_action("NEW", sid)
    created, stats = register_actions(
        S, sid, elements, url, from_action,
        force_stack=bool(a and (a["kind"] == "subgoal" or d["states"][sid]["write_ctx"])))
    d["at"] = sid
    info.update(stats)
    return "NEW", sid, info


def cmd_observe(args):
    S = Store(args.out)
    with S.locked() as S:
        if args.check:
            st = S.d["states"].get(args.check)
            if not st:
                die(f"unknown state {args.check}")
            with open(args.snapshot, encoding="utf-8", errors="replace") as f:
                els = parse_snapshot(f.read())
            toks = {token(e, args.url) for e in els}
            j = jaccard(toks, st["tokens"])
            ok = (url_tpl(args.url) == st["url_tpl"] and j >= 0.85) or j >= 0.93
            if ok:
                S.d["at"] = args.check
            print(f"{'MATCH' if ok else 'MISMATCH'} {args.check} similarity={j:.2f} url_tpl={url_tpl(args.url)} expected={st['url_tpl']}")
            return
        res, sid, info = observe_core(S, args.url, args.snapshot, args.from_action, args.title or "")
        print(f"{res} {sid or '-'} " + json.dumps(info, ensure_ascii=False))


def cmd_hidden(args):
    """Register hidden/disabled DOM controls found by the DOM scan (eval)."""
    S = Store(args.out)
    with S.locked() as S:
        st = S.d["states"].get(args.state)
        if not st:
            die(f"unknown state {args.state}")
        raw = open(args.file, encoding="utf-8", errors="replace").read()
        items = extract_json_array(raw)
        if items is None:
            print("WARN could not parse DOM scan output; nothing registered")
            return
        existing = set()
        for anc in same_url_lineage(S, args.state):
            existing |= {(S.d["actions"][x]["role"], norm_name(S.d["actions"][x]["name"])) for x in anc["actions"]}
        added = 0
        for it in items[:200]:
            name = (it.get("aria") or it.get("txt") or it.get("title") or "").strip()
            if not name:
                continue
            role = "link" if str(it.get("t", "")).upper() == "A" else "button"
            if (role, norm_name(name)) in existing:
                continue
            existing.add((role, norm_name(name)))
            gk = f"hidden|{role}|{norm_name(name)}"
            if gk in S.d["global_seen"]:
                continue  # the same hidden control was already registered on another screen
            S.d["global_seen"][gk] = args.state
            el = {"role": role, "name": name, "nth": 0, "url": it.get("href"), "region": "main",
                  "pos": 9999, "disabled": bool(it.get("dis")), "order": 9999, "box": None}
            kind = classify(el, True, S.m["scope"], st["url"])
            aid = S.nid("A")
            a = {"id": aid, "state": args.state, "role": role, "name": name, "nth": 0,
                 "url": it.get("href"), "region": "main", "pos": 9999, "kind": kind,
                 "depth": st["depth"] + 1, "status": "pending", "reason": "", "needs": [],
                 "retries": 0, "sd": 0, "flow": st.get("flow"), "disabled": bool(it.get("dis")),
                 "hidden": bool(it.get("hid")), "new_apis": 0, "result": None,
                 "token": f"{role}|{norm_name(name)}", "created": now()}
            S.d["actions"][aid] = a
            st["actions"].append(aid)
            if kind == "terminal":
                a["status"] = "deferred_terminal"; S.d["terminal"].append(aid)
                S.log_issue(aid, "skipped_session_terminating", "deferred to terminal phase (hidden control)")
            elif kind == "destructive" and S.m["destructive"] != "inline":
                if S.m["destructive"] in ("late", "free"):
                    a["status"] = "deferred_late"; S.d["late"].append(aid)
                else:
                    a["status"] = "skipped"; a["reason"] = "skipped_destructive"
                    S.log_issue(aid, "skipped_destructive", "destructive mode = skip")
            elif kind == "out_of_scope":
                a["status"] = "skipped"; a["reason"] = "out_of_scope"
            else:
                # hidden controls are tried after the visible ones of the same screen
                S.d["low"].append(aid)
            added += 1
        print(f"OK hidden registered={added} scanned={len(items)}")


def extract_json_array(raw):
    raw = raw.strip()
    # playwright-cli prints "### Result\n<json>\n### Ran Playwright code ..." : read the Result section only
    mres = re.search(r"###\s*Result\s*\n(.*?)(?:\n###\s|\Z)", raw, re.S)
    if mres:
        raw = mres.group(1).strip()
    for cand in (raw,):
        try:
            v = json.loads(cand)
            if isinstance(v, str):
                v = json.loads(v)
            if isinstance(v, list):
                return v
        except Exception:
            pass
    i, j = raw.find("["), raw.rfind("]")
    if i >= 0 and j > i:
        chunk = raw[i:j + 1]
        for c in (chunk, chunk.replace('\\"', '"')):
            try:
                v = json.loads(c)
                if isinstance(v, list):
                    return v
            except Exception:
                continue
    return None


def restore_plan(S, sid):
    d = S.d
    st = d["states"][sid]
    if st.get("alias_of"):
        sid, st = st["alias_of"], d["states"][st["alias_of"]]
    chain, cur, guard = [], sid, 0
    while guard < 60:
        s = d["states"][cur]
        if s.get("anchor") or not s.get("parent_action"):
            break
        pa = s["parent_action"]
        chain.append(pa)
        cur = d["actions"][pa]["state"]
        guard += 1
    anchor = d["states"][cur]
    return {"target": sid, "anchor_state": cur, "anchor_url": anchor["url"],
            "replay": list(reversed(chain))}


def pick_next(S):
    """Core of the algorithm. Returns an action id or a phase directive."""
    d, m = S.d, S.m
    lim = m["limits"]

    def pop_valid(lst, from_end=False):
        while d[lst]:
            aid = d[lst].pop() if from_end else d[lst].pop(0)
            a = d["actions"][aid]
            if a["status"] == "pending":
                return aid
        return None

    # end the active flow when its part of the stack is consumed
    if d["active_flow"] and len(d["stack"]) <= d["active_flow"]["base"]:
        S.event("flow_end", flow=d["active_flow"]["name"])
        d["active_flow"] = None

    if m["phase"] == "crawl":
        if d["counters"]["executed"] >= lim["max_actions"] and not m.get("budget_exhausted"):
            m["budget_exhausted"] = True
            rest = [x for lst in ("stack", "queue", "low") for x in d[lst]
                    if d["actions"][x]["status"] == "pending"]
            for x in rest:
                d["actions"][x]["status"] = "skipped"; d["actions"][x]["reason"] = "budget_exhausted"
            d["stack"], d["queue"], d["low"] = [], [], []
            d["counters"]["budget_skipped"] += len(rest)
            if rest:
                S.append("failed_flows.jsonl", {"ts": now(), "run_id": m["run_id"], "role": m["role"],
                                                "reason": "budget_exhausted", "category": "skipped",
                                                "detail": f"{len(rest)} actions not tried (max_actions={lim['max_actions']})"})
            m["phase"] = "final_pass"
            S.event("phase", phase="final_pass", reason="budget_exhausted")
        else:
            for lst, from_end in (("stack", True), ("queue", False), ("low", False)):
                aid = pop_valid(lst, from_end)
                if aid:
                    a = d["actions"][aid]
                    if a["kind"] == "flow" and not d["active_flow"] and m["strategy"] == "bfs_dfs":
                        a["flow_root"] = True
                    return aid
            m["phase"] = "final_pass"
            if m["final_pass"] == 0:
                d["counters"]["pass_progress_mark"] = d["counters"]["progress"]
            S.event("phase", phase="final_pass")

    if m["phase"] == "final_pass":
        while True:
            cand = [x for x in d["waiting"] if d["actions"][x]["status"] in ("waiting", "inactive_unknown")
                    and d["actions"][x]["retries"] < lim["max_retries"]]
            made_progress = d["counters"]["progress"] > d["counters"]["pass_progress_mark"]
            if (not cand or m.get("budget_exhausted") or m["final_pass"] >= lim["max_final_passes"]
                    or (m["final_pass"] > 0 and not made_progress)):
                break
            m["final_pass"] += 1
            d["counters"]["pass_progress_mark"] = d["counters"]["progress"]
            S.event("final_pass", n=m["final_pass"], candidates=len(cand))
            for x in cand:
                a = d["actions"][x]
                a["status"] = "pending"; a["retries"] += 1; a["final_pass"] = m["final_pass"]
                d["queue"].append(x)
            d["waiting"] = [x for x in d["waiting"] if x not in cand]
            # re-enter crawl phase to process them (new children are crawled too)
            m["phase"] = "crawl"
            return pick_next(S)
        # unresolved -> log once
        for x in list(d["waiting"]):
            a = d["actions"][x]
            if a["status"] in ("waiting", "inactive_unknown"):
                reason = "unmet_precondition" if a["status"] == "waiting" else "inactive_unknown"
                a["status"] = "failed"; a["reason"] = reason
                S.log_issue(x, reason, a.get("detail", "unresolved after final pass"),
                            evidence=a.get("evidence"))
        d["waiting"] = []
        m["phase"] = "late"
        # edits before deletions, so an item we created can be edited before it is removed
        d["late"].sort(key=lambda x: {"modify": 0, "destructive": 1, "bulk": 2}.get(d["actions"][x]["kind"], 1))
        S.event("phase", phase="late")

    if m["phase"] in ("late", "terminal"):
        # retries and subgoals pushed during these phases are served first
        aid = pop_valid("stack", True)
        if aid:
            return aid

    if m["phase"] == "late":
        # destructive actions run after the whole crawl so they cannot remove
        # data that other flows still need (issue 6)
        while d["late"]:
            x = d["late"].pop(0)
            if d["actions"][x]["status"] == "deferred_late":
                d["actions"][x]["status"] = "pending"
                return x
        # screens discovered during the late phase get one more crawl round
        pending = [x for lst in ("queue", "low") for x in d[lst] if d["actions"][x]["status"] == "pending"]
        if pending and not m.get("recrawl_done") and not m.get("budget_exhausted"):
            m["recrawl_done"] = True
            m["phase"] = "crawl"
            S.event("phase", phase="crawl", reason="recrawl after late phase", pending=len(pending))
            return pick_next(S)
        m["phase"] = "terminal"
        S.event("phase", phase="terminal")

    if m["phase"] == "terminal":
        order = []
        for x in d["terminal"]:
            a = d["actions"][x]
            if a["status"] != "deferred_terminal":
                continue
            if ACCOUNT_KILL_RE.search(a["name"]):
                a["status"] = "skipped"; a["reason"] = "terminal_not_allowed"
                S.log_issue(x, "terminal_not_allowed", "account deletion/deactivation is never executed")
                continue
            if PASSWORD_RE.search(a["name"]) and not m["allow_password_change"]:
                a["status"] = "skipped"; a["reason"] = "terminal_not_allowed"
                S.log_issue(x, "terminal_not_allowed", "password change disabled (allow_password_change=false)")
                continue
            order.append(x)
        # logout-like strictly last, and only ONE logout is executed per run
        non_logout = [x for x in order if not LOGOUT_RE.search(d["actions"][x]["name"])]
        logouts = [x for x in order if LOGOUT_RE.search(d["actions"][x]["name"])]
        for extra in logouts[1:]:
            d["actions"][extra]["status"] = "dup"; d["actions"][extra]["reason"] = logouts[0]
        seq = non_logout + logouts[:1]
        d["terminal"] = [x for x in d["terminal"] if x in seq]
        if seq:
            x = seq[0]
            d["terminal"].remove(x)
            d["actions"][x]["status"] = "pending"
            d["actions"][x]["terminal_last"] = (len(seq) == 1)
            return x
        if m.get("anon_sweep", True) and m.get("logged_out") and not m.get("anon_done"):
            m["phase"] = "anon"
            S.event("phase", phase="anon")
        else:
            m["phase"] = "done"
            S.event("phase", phase="done")

    if m["phase"] == "anon":
        # after the final logout: crawl what only a logged-out visitor sees (sign-up, login page,
        # public forms). Never log in again: login submits are skipped.
        since = m.get("logged_out_ts", "")
        budget = lim.get("anon_actions", 25)
        for lst, from_end in (("stack", True), ("queue", False), ("low", False)):
            while d[lst] and m.get("anon_count", 0) < budget:
                x = d[lst].pop() if from_end else d[lst].pop(0)
                a = d["actions"][x]
                if a["status"] != "pending":
                    continue
                if a.get("created", "") < since:
                    a["status"] = "skipped"; a["reason"] = "budget_exhausted"
                    continue
                if a["kind"] in ("terminal", "destructive", "modify", "bulk", "out_of_scope"):
                    a["status"] = "skipped"; a["reason"] = "skipped_session_terminating" \
                        if a["kind"] == "terminal" else "skipped_destructive"
                    continue
                st = d["states"].get(a["state"]) or {}
                if a["kind"] in ("submit", "flow", "click") and LOGIN_SUBMIT_RE.search(a["name"] or "") \
                        and not SIGNUP_RE.search(a["name"] or ""):
                    a["status"] = "skipped"; a["reason"] = "anon_login_skipped"
                    S.log_issue(x, "anon_login_skipped", "logged-out sweep never logs in again")
                    continue
                m["anon_count"] = m.get("anon_count", 0) + 1
                return x
        m["anon_done"] = True
        for lst in ("stack", "queue", "low"):
            for x in d[lst]:
                if d["actions"][x]["status"] == "pending":
                    d["actions"][x]["status"] = "skipped"; d["actions"][x]["reason"] = "budget_exhausted"
            d[lst] = []
        m["phase"] = "done"
        S.event("phase", phase="done", anon_actions=m.get("anon_count", 0))
    return None


def cmd_next(args):
    S = Store(args.out)
    with S.locked() as S:
        d = S.d
        if args.at:
            d["at"] = args.at
        # an action handed out earlier and never closed (no harvest/fail/retry/...) is closed now,
        # so it is reported instead of silently staying "running"
        for x, b in d["actions"].items():
            if b["status"] == "running" and b["kind"] != "subgoal":
                if not b.get("requeued"):
                    b["requeued"] = True; b["status"] = "pending"; b["retries"] += 1
                    # after the work already scheduled (a woken action or a flow step keeps its turn)
                    if S.m["phase"] == "crawl":
                        d["queue"].insert(0, x)
                    else:
                        d["stack"].insert(0, x)
                    S.event("requeue", action=x, reason="no_verdict")
                else:
                    b["status"] = "failed"; b["reason"] = "no_verdict"
                    S.log_issue(x, "no_verdict", "handed out twice by `next` and never closed with harvest/fail/retry")
        aid = pick_next(S)
        if not aid:
            print(json.dumps({"cmd": "DONE", "phase": S.m["phase"],
                              "hint": "run `report`, then end the role run"}, ensure_ascii=False))
            return
        a = d["actions"][aid]
        a["status"] = "running"
        if a["kind"] not in ("subgoal",):
            d["counters"]["executed"] += 1
        st = d["states"][a["state"]]
        at = d.get("at")
        at_ok = at == a["state"] or (at and d["states"].get(at, {}).get("alias_of") == a["state"])
        flags, hints = [], []
        if a.get("disabled"):
            flags.append("DISABLED")
            hints.append("Element was disabled when seen. Run the diagnosis ladder (SKILL.md §6) before giving up.")
        if a.get("hidden"):
            flags.append("HIDDEN")
            hints.append("Element is in the DOM but hidden. Reveal it (open menu/hover/scroll/resize) first.")
        if a["kind"] == "submit":
            hints.append("FORM: list fields with `inputs`, fill ALL of them with valid data, then click.")
        if a["kind"] == "search":
            hints.append("SEARCH: type a term seen on the site (e.g. a product name) and press Enter.")
        if a["kind"] == "select":
            hints.append("SELECT: open it and choose the first non-default option.")
        if a["kind"] == "flow" or a.get("flow"):
            hints.append(f"FLOW: go deep (DFS). Children of the next screen are pushed on the stack.")
        if a["kind"] == "subgoal":
            hints.append(f"SUBGOAL: run this producer to create '{a.get('resource')}' for {a.get('subgoal_for')}; "
                         f"then `produce --resource {a.get('resource')} --by {aid}` if it worked.")
        if S.m["phase"] == "late":
            if S.m["destructive"] == "free":
                hints.append("LATE (free mode): edit/delete is allowed on any record. Click it, accept the "
                             "confirm dialog of this action, complete any edit form with valid data.")
            else:
                hints.append("LATE (destructive): data may be destroyed. Accept a confirm dialog only for this action.")
        if S.m["phase"] == "terminal":
            hints.append("TERMINAL: session will end. Harvest, then run `relogin` unless this is the last one.")
            if a.get("terminal_last"):
                hints.append("This is the LAST logged-in action (logout). Harvest it, then continue with `next`: "
                             "the ledger runs a short logged-out sweep (sign-up/login pages) before DONE.")
        if S.m["phase"] == "anon":
            hints.append(f"ANON SWEEP: you are logged out on purpose. NEVER log in again and never run relogin. "
                         f"Fill sign-up/public forms with valid data containing SWTEST-{S.m['run_id']} "
                         f"(usernames: letters, digits, - _ . only).")
        if S.m["phase"] == "terminal" and d.get("last_terminal"):
            flags.append("RELOGIN_FIRST")
        out = {
            "cmd": "ACT", "action": aid, "kind": a["kind"], "role": a["role"], "name": a["name"],
            "nth": a["nth"], "state": a["state"], "state_url": st["url"], "at_ok": bool(at_ok),
            "phase": S.m["phase"], "flow": a.get("flow") or (d["active_flow"] or {}).get("name"),
            "depth": a["depth"], "retries": a["retries"], "flags": flags, "hint": " ".join(hints),
        }
        href = a.get("url") or ""
        if a["role"] == "link" and href and not href.startswith(("#", "javascript:", "mailto:", "tel:")) \
                and a["kind"] not in ("terminal", "out_of_scope"):
            full = href if re.match(r"^https?://", href) else urljoin(st["url"], href)
            if host_in_scope(url_parts(full)[1], S.m["scope"]):
                # a plain link: opening its URL directly is equivalent to clicking it
                out["direct"] = full
        if not at_ok:
            out["restore"] = restore_plan(S, a["state"])
        if S.m["phase"] == "terminal":
            d["last_terminal"] = aid
        # issue 3: edit/delete controls and the screens they open run under the strict guard
        write_action = (a["kind"] in ("modify", "destructive", "bulk") or st.get("write_ctx")) \
            and S.m["destructive"] != "free"
        mode_needed = "strict" if write_action else "normal"
        gstat = d.get("guard", {}).get("status", "off")
        if write_action:
            if gstat == "verified":
                hints.append("OWNERSHIP: `owncheck --action " + aid + " --pick` and prefer the OWNED ref. "
                             "No owned target: create one first with `need` (create-then-destroy), or click anyway: "
                             "the strict guard blocks writes to data you did not create and records the endpoint.")
            else:
                hints.append("OWNERSHIP (guard NOT verified): `owncheck --action " + aid + " --pick`; click ONLY an "
                             "OWNED ref; otherwise `need` to create one, else `fail " + aid + " --reason skipped_not_owned`.")
            href = a.get("url") or ""
            if a["role"] == "link" and href and not href.startswith(("#", "javascript:")):
                # a plain link is a GET navigation: the browser guard only stops writes (and GETs whose
                # path has a delete-like verb), so a toggle/remove link would reach the server.
                flags.append("GET_LINK")
                hints.append("GET LINK (" + href + "): the guard CANNOT stop this request. Click it ONLY if "
                             "`owncheck --pick` marks this exact link OWNED (created by this run); otherwise "
                             "`need` to create one, else `fail " + aid + " --reason skipped_not_owned`. "
                             "Never 'click anyway' here.")
            out["hint"] = " ".join(hints)
        out_dir = S.out
    status, mode = guard_sync(out_dir, mode_needed)
    out["guard"] = f"{status}:{mode}" if mode else status
    print(json.dumps(out, ensure_ascii=False))


def find_element(elements, a):
    cands = [e for e in elements if e["role"] == a["role"] and e["name"] == a["name"]]
    if not cands:
        cands = [e for e in elements if e["role"] == a["role"] and norm_name(e["name"]) == norm_name(a["name"])]
    if not cands and a["role"] in ("button", "link", "clickable"):
        cands = [e for e in elements if norm_name(e["name"]) == norm_name(a["name"])]
    if not cands:
        return None, []
    return cands[min(a.get("nth", 0), len(cands) - 1)], cands


def cmd_locate(args):
    S = Store(args.out)
    with S.locked(write=False) as S:
        a = S.d["actions"].get(args.action)
        if not a:
            die(f"unknown action {args.action}")
        els = parse_snapshot(open(args.snapshot, encoding="utf-8", errors="replace").read())
        el, cands = find_element(els, a)
        if el:
            print(f"REF {el['ref']}" + (" DISABLED" if el["disabled"] else "") +
                  f" candidates={len(cands)}")
            return
        names = [e["name"] for e in els if e["role"] == a["role"]]
        close = difflib.get_close_matches(a["name"], names, n=5, cutoff=0.5)
        print(f"NOTFOUND {a['role']} \"{a['name']}\" closest={json.dumps(close, ensure_ascii=False)}"
              + (" (was hidden: reveal it first)" if a.get("hidden") else ""))


def cmd_inputs(args):
    els = parse_snapshot(open(args.snapshot, encoding="utf-8", errors="replace").read())
    rows = [e for e in els if e["role"] in FIELD_ROLES]
    if not rows:
        print("NO_FIELDS")
        return
    for e in rows:
        flags = []
        if e["disabled"]:
            flags.append("disabled")
        if e["checked"]:
            flags.append("checked")
        print(f"{e['ref']}\t{e['role']}\t{e['name']}\t[{','.join(flags)}]"
              + (f"\tvalue={e['value'][:60]}" if e.get("value") else ""))
    if any(e.get("value") for e in rows if e["role"] in ("textbox", "spinbutton")):
        print("NOTE fields are pre-filled: if this is an EDIT form of an existing record, "
              "run `modify <A>` instead of submitting now (issue 3)")


REQ_LINE_RE = re.compile(
    r"^\s*#?\s*(?P<idx>\d+)\.\s*\[(?P<method>[A-Z]+)\]\s+(?P<url>\S+)(?:\s*=>\s*\[(?P<status>[^\]]+)\]\s*(?P<text>.*))?$")


# --------------------------------------------------------------------------
# Ownership (issue 3): ledger of data created by this run + browser write guard
# --------------------------------------------------------------------------
ID_RES = [re.compile(r"^\d+$"),
          re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I),
          re.compile(r"^[0-9a-f]{24}$", re.I), re.compile(r"^[0-9a-f]{16,}$", re.I),
          # opaque codes: letters AND digits, 8+ chars, no dot (coupon codes, order numbers, tokens)
          re.compile(r"^(?=[^.]*\d)(?=[^.]*[A-Za-z])[A-Za-z0-9%_~-]{8,}$")]
# responses of authentication endpoints carry the USER's id: never "data we created"
AUTH_PATH_RE = re.compile(r"(^|/)(login|log-in|signin|sign-in|logout|signout|auth|oauth|token|session|sessions|"
                          r"whoami|me|2fa|mfa|otp|captcha)([/_.-]|$)", re.I)
DESTR_PATH_RE = re.compile(r"(^|/)(delete|remove|destroy|purge|cancel|deactivate|archive|clear|reset)([/_-]|$)", re.I)
ID_KEY_RE = re.compile(r"^(id|_id|uuid|ids)$", re.I)


def is_id(s):
    return any(r.match(str(s)) for r in ID_RES)


def noun_of(path_tpl):
    segs = [s for s in path_tpl.split("/") if s and s != "{id}"]
    return segs[-1].lower() if segs else ""


def body_ids(obj, depth=0, out=None):
    """Values of id/_id/uuid/ids keys (foreign keys like ProductId are ignored)."""
    out = [] if out is None else out
    if depth > 3:
        return out
    if isinstance(obj, list):
        for x in obj[:20]:
            body_ids(x, depth + 1, out)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if ID_KEY_RE.match(str(k)) and not isinstance(v, (dict,)):
                for x in (v if isinstance(v, list) else [v]):
                    if x is not None and not isinstance(x, (dict, list, bool)):
                        out.append(str(x))
            elif isinstance(v, (dict, list)):
                body_ids(v, depth + 1, out)
    return out


def location_pairs(loc, req_url=""):
    """[(noun, id)] from a redirect target, e.g. /drafts/5/edit -> [("drafts", "5")].
    Ids already present in the request URL are not new (an edit that redirects back)."""
    req_segs = set(s for s in urlsplit(req_url).path.split("/") if s)
    out, prev = [], None
    for s in [x for x in urlsplit(loc).path.split("/") if x]:
        if is_id(s):
            if prev and s not in req_segs:
                out.append((prev.lower(), s))
        else:
            prev = s
    return out


LOCATION_RE = re.compile(r"^\s*location:\s*(\S+)", re.I | re.M)


def owned_pairs(d):
    return [[o["noun"], str(o["id"])] for o in d.get("owned", [])]


def write_decision(method, url, bids, mode, pairs):
    """Mirror of the browser guard. Returns (watched, allowed)."""
    method = method.upper()
    path = urlsplit(url).path
    segs = [s for s in path.split("/") if s]
    low = [s.lower() for s in segs]
    has_id = any(is_id(s) for s in segs)
    if method == "DELETE":
        watched = True
    elif method in ("PUT", "PATCH"):
        watched = mode == "strict" or (bool(segs) and is_id(segs[-1])) or bool(bids)
    elif method == "POST":
        watched = mode == "strict" or (bool(DESTR_PATH_RE.search(path)) and has_id)
    else:
        watched = bool(DESTR_PATH_RE.search(path)) and has_id
    if not watched:
        return False, True
    for noun, _ in pairs:
        if noun not in low:
            continue
        mine = {i for n, i in pairs if n == noun}
        for i, s in enumerate(low):
            if s != noun:
                continue
            targets = [x for x in segs[i + 1:] if is_id(x)] + list(bids)
            if targets and all(t in mine for t in targets):
                return True, True
    return True, False


def guard_js(mode, pairs, scope):
    return ("""async page => {
  const ctx = page.context();
  const OWNED = %s, SCOPE = %s, MODE = %s, PROBE = %s;
  const isId = s => /^\\d+$/.test(s) || /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s)
    || /^[0-9a-f]{24}$/i.test(s) || /^[0-9a-f]{16,}$/i.test(s);
  const DESTR = /(^|\\/)(delete|remove|destroy|purge|cancel|deactivate|archive|clear|reset)([\\/_-]|$)/i;
  const inScope = u => SCOPE.some(h => u.host === h || u.hostname === h ||
    (h.startsWith('*.') && (u.hostname.endsWith(h.slice(1)) || u.hostname === h.slice(2))));
  const bodyIds = r => { const out = [];
    let j; try { j = r.postDataJSON(); } catch (e) { return out; }
    const walk = (o, d) => { if (d > 3 || o === null || typeof o !== 'object') return;
      if (Array.isArray(o)) { o.slice(0, 20).forEach(x => walk(x, d + 1)); return; }
      for (const [k, v] of Object.entries(o)) {
        if (/^(id|_id|uuid|ids)$/i.test(k) && (v === null || typeof v !== 'object' || Array.isArray(v))) {
          (Array.isArray(v) ? v : [v]).forEach(x => { if (x !== null && typeof x !== 'object' && typeof x !== 'boolean') out.push(String(x)); });
        } else if (v && typeof v === 'object') walk(v, d + 1);
      } };
    walk(j, 0); return out; };
  await ctx.unroute('**/*').catch(() => {});
  await ctx.route('**/*', async route => {
    const r = route.request(); const m = r.method().toUpperCase();
    let u; try { u = new URL(r.url()); } catch (e) { return route.fallback(); }
    if (!inScope(u)) return route.fallback();
    const segs = u.pathname.split('/').filter(Boolean).map(s => { try { return decodeURIComponent(s); } catch (e) { return s; } });
    const low = segs.map(s => s.toLowerCase());
    const hasId = segs.some(isId);
    const bids = (m === 'GET' || m === 'HEAD') ? [] : bodyIds(r);
    let watched;
    if (m === 'DELETE') watched = true;
    else if (m === 'PUT' || m === 'PATCH') watched = MODE === 'strict' || (segs.length > 0 && isId(segs[segs.length - 1])) || bids.length > 0;
    else if (m === 'POST') watched = MODE === 'strict' || (DESTR.test(u.pathname) && hasId);
    else watched = DESTR.test(u.pathname) && hasId;
    if (!watched) return route.fallback();
    let ok = false;
    for (const [noun] of OWNED) {
      const mine = new Set(OWNED.filter(p => p[0] === noun).map(p => p[1]));
      low.forEach((s, i) => { if (ok || s !== noun) return;
        const t = segs.slice(i + 1).filter(isId).concat(bids);
        if (t.length > 0 && t.every(x => mine.has(x))) ok = true; });
      if (ok) break;
    }
    if (ok) return route.fallback();
    return route.fulfill({status: 409, contentType: 'application/json',
      body: JSON.stringify({swtest_guard: 'blocked', reason: 'target not created by this run', method: m, url: r.url()})});
  });
  return 'SWTEST_GUARD_OK mode=' + MODE + ' owned=' + OWNED.length;
}""" % (json.dumps(pairs), json.dumps(scope), json.dumps(mode), json.dumps(GUARD_PROBE)))


def guard_apply(out, session, mode, pairs, scope):
    path = os.path.join(out, "tmp", "guard.js")
    with open(path, "w") as f:
        f.write(guard_js(mode, pairs, scope))
    rc, o = pw(session, "run-code", f"--filename={path}")
    return ("SWTEST_GUARD_OK" in o), o


def guard_probe(session, method):
    js = (f"fetch('{GUARD_PROBE}/987654321', {{method: '{method}', headers: {{'Content-Type': 'application/json'}}, "
          f"body: '{{}}'}}).then(async r => r.status + ' ' + (await r.text()).slice(0, 120))")
    rc, o = pw(session, "eval", js)
    return ("409" in o and "swtest_guard" in o), o


def guard_sync(out, wanted_mode=None, force=False):
    """(Re)install the guard if it is verified and the owned list or the mode changed."""
    S = Store(out)
    with S.locked(write=False) as S0:
        g = S0.d.get("guard", {})
        if g.get("status") != "verified":
            return g.get("status", "off"), None
        mode = wanted_mode or g.get("mode") or "normal"
        need = force or mode != g.get("mode") or S0.d.get("owned_ver", 0) != g.get("ver", -1)
        pairs, scope, session = owned_pairs(S0.d), S0.m["scope"], S0.m["session"]
    if not need:
        return "verified", mode
    ok, o = guard_apply(out, session, mode, pairs, scope)
    with S.locked() as S1:
        g = S1.d.setdefault("guard", {})
        if ok:
            g["mode"], g["ver"] = mode, S1.d.get("owned_ver", 0)
        else:
            g["status"] = "failed"
            S1.event("guard_failed", output=o[:300])
    return ("verified" if ok else "failed"), mode


def record_requests(S, text, aid, calls=None, parsed=None):
    d, m = S.d, S.m
    a = d["actions"].get(aid) if aid else None
    new, seen_401, seen_5xx, total = [], 0, 0, 0
    calls = calls if calls is not None else []
    parsed = parsed if parsed is not None else []
    for line in text.splitlines():
        mm = REQ_LINE_RE.match(line)
        if not mm:
            continue
        method, url, status = mm.group("method"), mm.group("url"), (mm.group("status") or "").strip()
        sch, host, path, query, frag = url_parts(url)
        if not host_in_scope(host, m["scope"]) or is_static(path, method) or path.startswith(GUARD_PROBE):
            continue
        total += 1
        key, tp = api_key(method, url)
        code = int(status) if status.isdigit() else status or "?"
        calls.append(f"{key} [{code}]")
        parsed.append({"idx": mm.group("idx"), "method": method, "url": url, "key": key, "tp": tp, "code": code})
        if code == 401:
            seen_401 += 1
        if isinstance(code, int) and code >= 500:
            seen_5xx += 1
        S.append("api_capture.jsonl", {"ts": now(), "run_id": m["run_id"], "role": m["role"],
                                       "action": aid, "state": a["state"] if a else d.get("at"),
                                       "method": method, "url": url, "path_template": tp,
                                       "key": key, "status": code})
        api = d["apis"].get(key)
        if not api:
            khash = hashlib.sha1(key.encode()).hexdigest()[:10]
            d["apis"][key] = {"method": method, "path_template": tp, "sample_url": url,
                              "params": sorted(set(x.split("=", 1)[0] for x in query.split("&") if x))[:40],
                              "statuses": [code], "count": 1, "first_action": aid,
                              "actions": [aid] if aid else [], "source": "runtime",
                              "detail_file": f"req/{khash}.txt", "flow": a.get("flow") if a else None}
            new.append((mm.group("idx"), key, code, f"req/{khash}.txt"))
            if a:
                a["new_apis"] = a.get("new_apis", 0) + 1
            S.progress()
        else:
            api["count"] += 1
            if code not in api["statuses"] and len(api["statuses"]) < 8:
                api["statuses"].append(code)
            if aid and aid not in api["actions"] and len(api["actions"]) < 10:
                api["actions"].append(aid)
    return new, total, seen_401, seen_5xx


def cmd_api(args):
    S = Store(args.out)
    with S.locked() as S:
        text = open(args.file, encoding="utf-8", errors="replace").read()
        new, total, s401, s5xx = record_requests(S, text, args.action)
        for idx, key, code, f in new:
            print(f"NEW idx={idx} {key} [{code}] -> fetch: playwright-cli -s={S.m['session']} request {idx} --filename={os.path.join(S.out, f)}")
        print(f"OK requests={total} new_endpoints={len(new)}" + (f" SESSION_SUSPECT(401x{s401})" if s401 else "")
              + (f" SERVER_ERROR(5xx x{s5xx})" if s5xx else ""))


def need_core(S, aid, needs, evidence=""):
    d, m, lim = S.d, S.m, S.m["limits"]
    a = d["actions"][aid]
    S.remove_everywhere(aid)
    a["needs"] = sorted(set(a.get("needs", []) + needs))
    if evidence:
        a["evidence"] = evidence[:400]
    missing = [r for r in a["needs"] if d["resources"].get(r, 0) <= 0]
    if not missing:
        a["status"] = "pending"; a["retries"] += 1
        d["stack"].append(aid)
        return "READY", []
    if a["retries"] >= lim["max_retries"]:
        a["status"] = "waiting"; d["waiting"].append(aid)
        return "WAIT_MAX_RETRIES", missing
    if a.get("sd", 0) >= lim["max_subgoal_depth"]:
        a["status"] = "waiting"; d["waiting"].append(aid)
        return "WAIT_SUBGOAL_DEPTH", missing
    # find producers for the first missing resource
    plans = []
    for r in missing:
        # cycle check: is `aid` itself (transitively) a producer of what it needs?
        chain, cur, guard = set(), aid, 0
        while cur and guard < 20:
            chain.add(cur)
            cur = d["actions"].get(cur, {}).get("subgoal_for")
            guard += 1
        cands = list(d["producers"].get(r, []))
        if not cands:
            pat = re.compile(SEED_PRODUCERS.get(r, re.escape(r.replace("_", " "))), re.I)
            cands = [x for x, ac in d["actions"].items()
                     if pat.search(ac["name"] or "") and ac["kind"] not in ("terminal", "subgoal")
                     and ac["status"] not in ("skipped",)]
            cands.sort(key=lambda x: (d["actions"][x]["status"] != "done", d["actions"][x]["depth"]))
        cands = [x for x in cands if x not in chain and d["actions"][x].get("clone_of") not in chain]
        if not cands:
            continue
        src = d["actions"][cands[0]]
        cid = S.nid("A")
        clone = {k: v for k, v in src.items() if k not in ("id", "status", "result", "new_apis", "retries")}
        clone.update({"id": cid, "kind": "subgoal", "status": "pending", "retries": 0,
                      "clone_of": src["id"], "subgoal_for": aid, "resource": r,
                      "sd": a.get("sd", 0) + 1, "needs": [], "new_apis": 0, "result": None,
                      "disabled": False, "created": now()})
        d["actions"][cid] = clone
        plans.append((r, cid, src["id"]))
    if not plans:
        a["status"] = "waiting"; d["waiting"].append(aid)
        return "WAIT_NO_PRODUCER", missing
    # retry `aid` after the subgoals: push aid first, then subgoals on top
    a["status"] = "pending"; a["retries"] += 1
    d["stack"].append(aid)
    for r, cid, src in reversed(plans):
        d["stack"].append(cid)
    S.event("subgoal", action=aid, plans=[{"resource": r, "subgoal": c, "from": s} for r, c, s in plans])
    return "SUBGOAL", plans


def cmd_need(args):
    S = Store(args.out)
    with S.locked() as S:
        if args.action not in S.d["actions"]:
            die(f"unknown action {args.action}")
        res, extra = need_core(S, args.action, [x.strip() for x in args.needs.split(",") if x.strip()],
                               args.evidence or "")
        if res == "SUBGOAL":
            for r, cid, src in extra:
                print(f"SUBGOAL {cid} creates '{r}' (copy of {src}); {args.action} will be retried after it")
        elif res == "READY":
            print(f"READY {args.action} requeued (needs already satisfied)")
        else:
            print(f"{res} {args.action} parked in waiting; missing={','.join(extra)} "
                  f"(woken by `produce`, retried in final pass)")


def wake(S, resource):
    d = S.d
    woke = []
    for x in list(d["waiting"]):
        a = d["actions"][x]
        if a["status"] != "waiting" or resource not in a.get("needs", []):
            continue
        if all(d["resources"].get(r, 0) > 0 for r in a["needs"]):
            a["status"] = "pending"
            a["retries"] += 1  # a wake-up is a new attempt
            d["waiting"].remove(x)
            d["stack"].append(x)
            woke.append(x)
    return woke


def cmd_produce(args):
    S = Store(args.out)
    with S.locked() as S:
        d = S.d
        d["resources"][args.resource] = d["resources"].get(args.resource, 0) + args.count
        if args.by:
            src = d["actions"].get(args.by, {}).get("clone_of") or args.by
            lst = d["producers"].setdefault(args.resource, [])
            if src not in lst:
                lst.insert(0, src)
        woke = wake(S, args.resource)
        S.event("produce", resource=args.resource, by=args.by, now=d["resources"][args.resource], woke=woke)
        print(f"OK {args.resource}={d['resources'][args.resource]}" + (f" WOKE {','.join(woke)}" if woke else ""))


def cmd_consume(args):
    S = Store(args.out)
    with S.locked() as S:
        d = S.d
        d["resources"][args.resource] = max(0, d["resources"].get(args.resource, 0) - args.count)
        S.event("consume", resource=args.resource, now=d["resources"][args.resource])
        print(f"OK {args.resource}={d['resources'][args.resource]}")


def cmd_retry(args):
    S = Store(args.out)
    with S.locked() as S:
        a = S.d["actions"].get(args.action) or die(f"unknown action {args.action}")
        if a["retries"] < S.m["limits"]["max_retries"]:
            a["retries"] += 1; a["status"] = "pending"
            if args.detail:
                a["detail"] = args.detail
            S.remove_everywhere(args.action)
            S.d["stack"].append(args.action)
            print(f"RETRY {args.action} attempt={a['retries']} (it is the next action)")
        else:
            a["status"] = "failed"; a["reason"] = args.reason
            S.remove_everywhere(args.action)
            S.log_issue(args.action, args.reason, args.detail or "", screenshot=args.screenshot)
            print(f"FAILED {args.action} reason={args.reason} (max retries reached, logged)")


def cmd_defer(args):
    """inactive_unknown: keep evidence, retry in the final pass."""
    S = Store(args.out)
    with S.locked() as S:
        a = S.d["actions"].get(args.action) or die(f"unknown action {args.action}")
        a["status"] = "inactive_unknown"; a["evidence"] = (args.evidence or "")[:600]
        a["detail"] = args.detail or "disabled/hidden, cause unknown"
        S.remove_everywhere(args.action)
        S.d["waiting"].append(args.action)
        print(f"DEFERRED {args.action} -> final pass")


def cmd_mark(args):
    S = Store(args.out)
    with S.locked() as S:
        a = S.d["actions"].get(args.action) or die(f"unknown action {args.action}")
        if args.status == "done" and a["kind"] in ("submit", "modify", "destructive", "bulk", "flow") \
                and a.get("result") is None:
            die(f"REFUSED {args.action} is a {a['kind']} control and was never harvested: click it and run "
                f"`harvest --action {args.action}`, or `fail {args.action} --reason <reason>` if it cannot be done.")
        S.remove_everywhere(args.action)
        a["status"] = args.status
        if args.detail:
            a["detail"] = args.detail
        if args.status == "hidden_by_role":
            S.log_issue(args.action, "hidden_by_role", args.detail or "", evidence=args.evidence)
        if args.status == "done":
            S.progress()
        print(f"OK {args.action} -> {args.status}")


def cmd_fail(args):
    S = Store(args.out)
    with S.locked() as S:
        a = S.d["actions"].get(args.action) or die(f"unknown action {args.action}")
        if args.reason not in REASONS:
            print(f"WARN unknown reason '{args.reason}', logged anyway")
        S.remove_everywhere(args.action)
        a["status"] = "failed" if REASONS.get(args.reason, "failed") in ("failed", "blocked") else "skipped"
        a["reason"] = args.reason
        S.log_issue(args.action, args.reason, args.detail or "", screenshot=args.screenshot,
                    request=args.request, evidence=args.evidence)
        print(f"OK logged {args.action} {args.reason}")


def cmd_session(args):
    S = Store(args.out)
    with S.locked() as S:
        d = S.d
        if args.event == "lost":
            d["counters"]["session_lost"] += 1
            a = d["actions"].get(args.action) if args.action else None
            if a and d["meta"]["phase"] not in ("terminal",):
                # the action that killed the session is a terminal action we did not recognise
                a["kind"] = "terminal"; a["status"] = "deferred_terminal"
                if args.action not in d["terminal"]:
                    d["terminal"].append(args.action)
                S.log_issue(args.action, "skipped_session_terminating",
                            "this action ended the session; reclassified as terminal")
            S.event("session_lost", action=args.action)
            print("OK session lost recorded. Now: `relogin`, then continue with `next`.")
        elif args.event == "restored":
            d["counters"]["relogin_ok"] += 1
            S.event("session_restored")
            print("OK")
        elif args.event == "relogin_failed":
            S.event("relogin_failed")
            if args.action:
                S.log_issue(args.action, "session_lost", "relogin failed")
            print("OK logged. Stop the run and report (session cannot be restored).")


CONTEXT_JS = ("el => { const c = el.closest('tr,[role=row],li,[role=listitem],[role=article],article,mat-row,"
              "mat-card,.card,[role=dialog],form') || el.parentElement; const attrs = [...el.attributes].map("
              "a => a.name + '=' + a.value).join(' '); const a = el.closest('a'); return JSON.stringify({ctx: "
              "((c && c.innerText) || '').replace(/\\s+/g, ' ').slice(0, 500), attrs, href: a ? a.href : '', "
              "url: location.href}); }")


def parse_eval_json(out):
    m = re.search(r"### Result\s*\n(.*?)(\n###|\Z)", out, re.S)
    raw = (m.group(1) if m else out).strip()
    for _ in range(2):
        try:
            raw = json.loads(raw)
        except Exception:
            break
        if isinstance(raw, dict):
            return raw
    return None


def cmd_guard(args):
    S = Store(args.out)
    with S.locked(write=False) as S0:
        session, out, scope, pairs = S0.m["session"], S0.out, S0.m["scope"], owned_pairs(S0.d)
    if args.op == "status":
        with S.locked(write=False) as S1:
            g = S1.d.get("guard", {})
            print(f"GUARD status={g.get('status', 'off')} mode={g.get('mode')} owned={len(pairs)}")
        return
    if args.op == "off":
        pw(session, "run-code", "async page => { await page.context().unroute('**/*').catch(() => {}); return 'off'; }")
        with S.locked() as S1:
            S1.d["guard"] = {"status": "off", "mode": None}
        print("GUARD off. Ownership is now checked by `owncheck` only.")
        return
    with S.locked(write=False) as S0:
        free = S0.m["destructive"] == "free"
    if free:
        pw(session, "run-code", "async page => { await page.context().unroute('**/*').catch(() => {}); return 'off'; }")
        with S.locked() as S1:
            S1.d["guard"] = {"status": "disabled", "mode": None}
            S1.event("guard", verified=False, disabled=True)
        print("GUARD DISABLED (DESTRUCTIVE=free): edit and delete any record, no ownership checks. "
              "Ids the run creates are still listed in owned_resources.json for information.")
        return
    # on: install + self-test with harmless probe requests (they never reach the server)
    report = []
    ok1, o1 = guard_apply(out, session, "normal", pairs, scope)
    p1, t1 = guard_probe(session, "DELETE") if ok1 else (False, o1)
    ok2, o2 = guard_apply(out, session, "strict", pairs, scope) if p1 else (False, "")
    p2, t2 = guard_probe(session, "POST") if ok2 else (False, o2)
    ok3, o3 = guard_apply(out, session, "normal", pairs, scope) if p2 else (False, "")
    verified = ok1 and p1 and ok2 and p2 and ok3
    with S.locked() as S1:
        S1.d["guard"] = {"status": "verified" if verified else "unverified", "mode": "normal" if verified else None,
                         "ver": S1.d.get("owned_ver", 0)}
        S1.event("guard", verified=verified)
    # probe requests stay in the browser log but are ignored by the ledger (path /__swtest_guard_probe)
    if verified:
        print("GUARD VERIFIED: DELETE/PUT/PATCH (and every write during edit/delete actions) aimed at data not "
              "created by this run is blocked in the browser and recorded.")
    else:
        detail = (t1 if not p1 else t2)[:300]
        print("GUARD UNVERIFIED -> fallback: before every edit/delete action run `owncheck --action <A> --pick` "
              f"and click only an OWNED ref. Detail: {detail}")


def cmd_owncheck(args):
    S = Store(args.out)
    with S.locked(write=False) as S0:
        a = S0.d["actions"].get(args.action) or die(f"unknown action {args.action}")
        session, out = S0.m["session"], S0.out
        marker = f"swtest-{S0.m['run_id']}".lower()
        owned = [o for o in S0.d.get("owned", []) if not o.get("deleted")]
        gstat = S0.d.get("guard", {}).get("status", "off")
    snap = os.path.join(out, "snaps", "current.yaml")
    els = parse_snapshot(open(snap, encoding="utf-8", errors="replace").read())
    el, cands = find_element(els, a)
    if not el:
        print(f"NOTFOUND {a['role']} \"{a['name']}\" on the current screen (data gone? use `need`)")
        return
    if not args.pick:
        cands = [el]
    verdicts = []
    for c in cands[:15]:
        rc, o = pw(session, "eval", CONTEXT_JS, c["ref"])
        info = parse_eval_json(o) or {}
        ctx = (info.get("ctx") or "").lower()
        hay = " ".join([info.get("attrs", ""), info.get("href", ""), info.get("url", "")]).lower()
        if marker and marker in ctx:
            verdicts.append((c["ref"], "OWNED", "marker"))
            break
        ids = set(re.findall(r"[0-9a-f]{8}-[0-9a-f-]{27}|[0-9a-f]{24}|\b\d+\b", hay))
        hit = [o for o in owned if o["noun"] in hay and o["id"] in ids]
        if hit:
            verdicts.append((c["ref"], "OWNED", f"id {hit[0]['noun']}#{hit[0]['id']}"))
            break
        other = "swtest-" in ctx
        verdicts.append((c["ref"], "NOT_OWNED", "other run's data" if other else "no marker / owned id"))
    with S.locked() as S1:
        S1.d["actions"][args.action]["ownership"] = verdicts[-1][1:] if verdicts else None
    win = [v for v in verdicts if v[1] == "OWNED"]
    if win:
        print(f"OWNED REF {win[0][0]} via {win[0][2]} (checked {len(verdicts)})")
        return
    if gstat == "verified":
        print(f"NOT_OWNED checked={len(verdicts)}. Options: (1) create one first: `need {args.action} --needs <resource>`; "
              f"(2) click REF {verdicts[0][0]} anyway: the verified guard blocks the write and records the endpoint.")
    else:
        print(f"NOT_OWNED checked={len(verdicts)}. Guard not verified: do NOT click. Create one first with "
              f"`need {args.action} --needs <resource>`, otherwise `fail {args.action} --reason skipped_not_owned`.")


def cmd_owned(args):
    S = Store(args.out)
    with S.locked(write=False) as S:
        items = S.d.get("owned", [])
        live = [o for o in items if not o.get("deleted")]
        print(f"OWNED total={len(items)} live={len(live)} deleted={len(items) - len(live)}")
        for o in items[-args.last:]:
            print(f"  {o['noun']}#{o['id']}\t{'deleted' if o.get('deleted') else 'live'}\tby {o['created_by']}\t{o.get('action')}")


def cmd_modify(args):
    """The agent judged that this action edits an existing record: run it in the late phase."""
    S = Store(args.out)
    with S.locked() as S:
        a = S.d["actions"].get(args.action) or die(f"unknown action {args.action}")
        S.remove_everywhere(args.action)
        a["kind"] = "modify"
        if S.m["destructive"] == "free":
            a["status"] = "pending"
            S.d["stack"].append(args.action)
            print(f"OK {args.action}: free mode, edits run inline (pushed on the stack)")
            return
        if S.m["destructive"] == "skip":
            a["status"] = "skipped"; a["reason"] = "skipped_destructive"
            S.log_issue(args.action, "skipped_destructive", "edit of an existing record; destructive mode = skip")
            print(f"OK {args.action} skipped (destructive mode = skip)")
            return
        a["status"] = "deferred_late"
        S.d["late"].append(args.action)
        print(f"OK {args.action} moved to the late phase (runs under the strict write guard)")


def cmd_terminal(args):
    """The agent judged that this action would end the session: run it last."""
    S = Store(args.out)
    with S.locked() as S:
        a = S.d["actions"].get(args.action) or die(f"unknown action {args.action}")
        S.remove_everywhere(args.action)
        a["kind"] = "terminal"; a["status"] = "deferred_terminal"
        S.d["terminal"].append(args.action)
        S.log_issue(args.action, "skipped_session_terminating", args.detail or "judged session-ending by agent")
        print(f"OK {args.action} moved to the terminal queue (runs at the very end)")


def cmd_flow(args):
    S = Store(args.out)
    with S.locked() as S:
        d = S.d
        if args.op == "start":
            d["active_flow"] = {"name": args.name, "root": args.action, "base": len(d["stack"]), "started": now()}
            if args.action and args.action in d["actions"]:
                d["actions"][args.action]["flow"] = args.name
            S.event("flow_start", flow=args.name, action=args.action, manual=True)
        else:
            S.event("flow_end", flow=(d["active_flow"] or {}).get("name"), manual=True)
            d["active_flow"] = None
        print("OK")


def cmd_static(args):
    S = Store(args.out)
    with S.locked() as S:
        n = 0
        for line in open(args.file, encoding="utf-8", errors="replace"):
            line = line.strip()
            mm = re.match(r"^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|ANY)?\s*(\S*/\S*)", line, re.I)
            if not mm or not mm.group(2).startswith(("/", "http")):
                continue
            method = (mm.group(1) or "ANY").upper()
            path = mm.group(2)
            if path.startswith("http"):
                path = urlsplit(path).path
            key = f"{method} {path_template(path)}"
            runtime_same = any(k.split(" ", 1)[1].split("?")[0] == path_template(path) for k in S.d["apis"])
            if key in S.d["apis"] or (method == "ANY" and runtime_same):
                continue
            S.d["apis"][key] = {"method": method, "path_template": path_template(path), "sample_url": path,
                                "statuses": [], "count": 0, "first_action": None, "actions": [],
                                "source": "static", "detail_file": None, "flow": None}
            n += 1
        print(f"OK static endpoints added={n} (marked: discovered statically, not executed)")


def cmd_status(args):
    S = Store(args.out)
    with S.locked(write=False) as S:
        d = S.d
        st = {}
        for a in d["actions"].values():
            st[a["status"]] = st.get(a["status"], 0) + 1
        real_states = len([s for s in d["states"].values() if not s.get("alias_of")])
        print(f"phase={S.m['phase']} executed={d['counters']['executed']}/{S.m['limits']['max_actions']} "
              f"states={real_states} apis={len(d['apis'])} queue={len(d['queue'])} stack={len(d['stack'])} "
              f"low={len(d['low'])} waiting={len(d['waiting'])} late={len(d['late'])} terminal={len(d['terminal'])} "
              f"flow={(d['active_flow'] or {}).get('name')} resources={json.dumps(d['resources'])}")
        print("actions: " + ", ".join(f"{k}={v}" for k, v in sorted(st.items())))


# --------------------------------------------------------------------------
# Browser helpers (thin wrappers around playwright-cli). The agent stays in
# charge: every helper prints what happened and what to do if it failed.
# --------------------------------------------------------------------------
DOM_SCAN_JS = (
    "(() => { const q='button,a[href],[role=button],[role=menuitem],[role=tab],[role=link],"
    "input[type=submit],input[type=button]'; const out=[]; for (const e of document.querySelectorAll(q)) {"
    " const s=getComputedStyle(e); const hid = s.display==='none'||s.visibility==='hidden'||e.getClientRects().length===0;"
    " const dis = !!(e.disabled || e.getAttribute('aria-disabled')==='true' || s.pointerEvents==='none');"
    " if (!hid && !dis) continue; const txt=(e.innerText||e.value||'').trim().replace(/\\s+/g,' ').slice(0,60);"
    " out.push({t:e.tagName, txt, aria:e.getAttribute('aria-label'), title:e.getAttribute('title'),"
    " href:e.getAttribute('href'), dis, hid}); if (out.length>=200) break; } return out; })()"
)


# every <form> on the page: method, action and input names (hidden ones too). Lets the inventory
# list a form endpoint and its parameters even when the form is never submitted.
FORMS_JS = (
    "(() => { const out=[]; for (const f of Array.from(document.forms).slice(0,60)) {"
    " const m=(f.getAttribute('method')||'get').toUpperCase();"
    " let act; try { act=new URL(f.getAttribute('action')||'', location.href).href; } catch(e) { continue; }"
    " const ps=[], hid=[]; for (const e of Array.from(f.elements)) { const n=e.getAttribute && e.getAttribute('name');"
    " if (!n) continue; ps.push(n); if ((e.type||'')==='hidden') hid.push(n); }"
    " const sub=Array.from(f.querySelectorAll('button,input[type=submit]')).map(b=>(b.innerText||b.value||'').trim())"
    ".filter(Boolean).slice(0,3);"
    " out.push({m, act, ps:[...new Set(ps)], hid:[...new Set(hid)], sub, pw:!!f.querySelector('input[type=password]')}); }"
    " return out; })()"
)


def record_forms(S, items, sid):
    """Merge a FORMS_JS result into d['forms']; returns the number of new form endpoints."""
    d, m = S.d, S.m
    forms = d.setdefault("forms", {})
    added = 0
    for f in items or []:
        try:
            meth = (f.get("m") or "GET").upper()
            act = f.get("act") or ""
            sch, host, path, query, frag = url_parts(act)
            if not host_in_scope(host, m["scope"]) or is_static(path, meth):
                continue
            params = [p for p in (f.get("ps") or []) if isinstance(p, str)][:40]
            if meth == "GET":
                base = act.split("?", 1)[0].split("#", 1)[0]
                act = base + ("?" + "&".join(f"{p}=" for p in params) if params else "")
            key, tp = api_key(meth if meth in ("GET", "POST") else "POST", act)
        except Exception:
            continue
        e = forms.get(key)
        if not e:
            forms[key] = {"method": meth, "path_template": tp, "sample": act, "params": params,
                          "hidden": f.get("hid") or [], "submit": f.get("sub") or [], "state": sid,
                          "password": bool(f.get("pw"))}
            added += 1
        else:
            e["params"] = sorted(set(e["params"]) | set(params))[:60]
            e["hidden"] = sorted(set(e["hidden"]) | set(f.get("hid") or []))[:40]
    return added


def param_names(text):
    """Parameter names of a request body: JSON object keys or form-urlencoded names."""
    t = (text or "").strip()
    if not t:
        return []
    try:
        v = json.loads(t)
        if isinstance(v, dict):
            return sorted(str(k) for k in v.keys())[:40]
        return []
    except Exception:
        pass
    if "=" in t and "\n" not in t[:2000] and len(t) < 20000:
        names = [unquote_plus(x.split("=", 1)[0]) for x in t.split("&") if "=" in x]
        return sorted(set(n for n in names if n and len(n) < 60))[:40]
    return []


UPLOAD_DIR = None          # set by main(): <OUT>/tmp
_PNG_1PX = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                         "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
_PDF_MIN = (b"%PDF-1.1\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>"
            b"endobj 3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 10 10]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")


def upload_files():
    """Harmless test files the agent (or the ledger) can give to a file chooser."""
    d = UPLOAD_DIR or "/tmp"
    os.makedirs(d, exist_ok=True)
    out = []
    for name, data in (("swtest-upload.png", _PNG_1PX), ("swtest-upload.pdf", _PDF_MIN)):
        f = os.path.join(d, name)
        if not os.path.exists(f):
            with open(f, "wb") as fh:
                fh.write(data)
        out.append(f)
    return out


PROXY_CONFIG_NAME = "proxy-config.json"
PROXY_PASSWORD_RE = re.compile(r"^[0-9a-f]{64}$")


def pw_env():
    """Environment for playwright-cli, the same as ARTEX's own playwright-cli skill
    ("ARTEX Browser Runtime Configuration"):

    * always PLAYWRIGHT_MCP_BROWSER=chromium (the CLI defaults to Google Chrome, which
      the image does not ship; agent env is filtered, so no image ENV reaches us);
    * managed crawl (ARTEX_CRAWL_PROXY): TMPDIR=$HOME/pw-tmp/<sha256(session)[:32]> so
      every call of this worker talks to the same browser daemon, and the browser goes
      through the tagging proxy: via PLAYWRIGHT_MCP_PROXY_SERVER, or, when the proxy
      requires authentication (ARTEX 7: ARTEX_CRAWL_PROXY_AUTH_REQUIRED=1), via a private
      config file passed to `open` with --config (see pw_argv)."""
    env = dict(os.environ)
    env.setdefault("PLAYWRIGHT_MCP_BROWSER", "chromium")
    proxy = env.get("ARTEX_CRAWL_PROXY")
    if not proxy:
        return env
    session = env.get("ARTEX_CRAWL_SESSION") or "default"
    if env.get("HOME"):
        base = os.path.join(env["HOME"], "pw-tmp")
        tmp = os.path.join(base, hashlib.sha256(session.encode()).hexdigest()[:32])
        for d in (base, tmp):
            if os.path.islink(d):
                die(f"unexpected symlink {d}: stop and report")
        os.makedirs(tmp, mode=0o700, exist_ok=True)
        os.chmod(tmp, 0o700)
        env["TMPDIR"] = tmp
    # The tagging proxy re-signs HTTPS with its own CA, which the browser does not
    # trust. Accepting it is safe: both proxies behind the browser verify the real
    # target certificate (mitmdump ssl_insecure=false, ARTEX native proxy).
    env["PLAYWRIGHT_MCP_IGNORE_HTTPS_ERRORS"] = "true"
    if env.get("ARTEX_CRAWL_PROXY_AUTH_REQUIRED") == "1":
        env.pop("PLAYWRIGHT_MCP_PROXY_SERVER", None)
        env.pop("PLAYWRIGHT_MCP_PROXY_BYPASS", None)
    else:
        env["PLAYWRIGHT_MCP_PROXY_SERVER"] = proxy
        env.setdefault("PLAYWRIGHT_MCP_PROXY_BYPASS", "<-loopback>")
    return env


def managed_browser_config(env):
    """Write the private browser config ARTEX 7 requires when its tagging proxy needs
    authentication; return its path, or None when no config is needed. The password
    is never printed."""
    if env.get("ARTEX_CRAWL_PROXY_AUTH_REQUIRED") != "1":
        return None
    password = env.get("ARTEX_CRAWL_PROXY_PASSWORD") or ""
    if not PROXY_PASSWORD_RE.fullmatch(password):
        die("ARTEX_CRAWL_PROXY_AUTH_REQUIRED=1 but the assigned proxy credential is missing or invalid: "
            "stop and report (never open the browser without the proxy)")
    tmp = env.get("TMPDIR") or die("no TMPDIR for the managed browser config (HOME unset?)")
    path = os.path.join(tmp, PROXY_CONFIG_NAME)
    config = {"browser": {"browserName": "chromium", "launchOptions": {
        "headless": True, "proxy": {"server": env["ARTEX_CRAWL_PROXY"], "username": "artex-crawl",
                                    "password": password, "bypass": "<-loopback>"}},
        # see pw_env: the tagging proxy's MITM CA is not in the browser's trust store
        "contextOptions": {"ignoreHTTPSErrors": True}}}
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(config, f)
    os.replace(path + ".tmp", path)
    return path


def pw_argv(argv, env):
    """`open` gets the managed proxy config when the proxy requires authentication."""
    argv = list(argv)
    if argv and argv[0] == "open" and not any(a.startswith("--config") for a in argv):
        cfg = managed_browser_config(env)
        if cfg:
            argv.append(f"--config={cfg}")
    return argv


MANAGED_IDENTITY_URL = "http://artex-session.invalid/identity"


def managed_identity(timeout=5):
    """Ask the tagging proxy (ARTEX_CRAWL_PROXY) who it is. The proxy answers this
    reserved host itself and never forwards it, so the answer is the operator's
    configuration (account, role, target, write policy), not something the agent chose."""
    import urllib.request
    proxy = os.environ.get("ARTEX_CRAWL_PROXY")
    if not proxy:
        return None, "ARTEX_CRAWL_PROXY is not set (not a managed crawl)"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    req = urllib.request.Request(MANAGED_IDENTITY_URL)
    password = os.environ.get("ARTEX_CRAWL_PROXY_PASSWORD") or ""
    if os.environ.get("ARTEX_CRAWL_PROXY_AUTH_REQUIRED") == "1" and PROXY_PASSWORD_RE.fullmatch(password):
        # ARTEX 7 answers identity before checking auth and strips this header; sending
        # it keeps the preflight working behind any proxy that authenticates first.
        import base64
        req.add_header("Proxy-Authorization",
                       "Basic " + base64.b64encode(f"artex-crawl:{password}".encode()).decode())
    try:
        with opener.open(req, timeout=timeout) as r:
            body = r.read(16385)
        if len(body) > 16384:
            return None, "identity answer too large"
        return json.loads(body), None
    except Exception as e:  # noqa: BLE001 - report any failure as one line
        return None, f"{type(e).__name__}: {e}"


MANAGED_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def managed_paths(ident):
    """RUN_ID and OUT of a managed crawl. One ledger per registered proxy session:
    every account (even two accounts of the same role, running in parallel) and every
    re-run (a new proxy = a new session id) gets its own folder under the shared
    executor HOME, while all intents of one task resume the same ledger."""
    home = os.environ.get("HOME") or die("HOME is not set: stop and report")
    project, session, role = (ident.get("project_id"), ident.get("session_id"), ident.get("role_tag"))
    for name, value in (("project_id", project), ("session_id", session), ("role_tag", role)):
        if not isinstance(value, str) or not MANAGED_ID_RE.fullmatch(value):
            return None, None, f"proxy identity has no valid {name}"
    run_id = f"{project}-{session}"
    return run_id, os.path.join(home, "crawl", run_id, role), None


def managed_peers(ident, own_out):
    """Finished or running ledgers of other sessions of the same project (for --reference)."""
    home = os.environ.get("HOME") or ""
    peers = []
    for state in sorted(glob.glob(os.path.join(home, "crawl", f"{ident.get('project_id')}-*", "*", "state.json"))):
        if os.path.dirname(os.path.abspath(state)) == os.path.abspath(own_out):
            continue
        try:
            with open(state) as f:
                m = json.load(f).get("meta", {})
        except (OSError, ValueError):
            continue
        peers.append((m.get("rank", "?"), m.get("role", "?"), m.get("phase", "?"), state))
    return peers


def cmd_managed(args):
    """Managed-crawl preflight: proxy identity, browser session name, write policy, paths."""
    ident, err = managed_identity()
    live = os.environ.get("ARTEX_CRAWL_SESSION")
    if ident is None:
        if os.environ.get("ARTEX_CRAWL_PROXY"):
            print(f"ERROR managed proxy did not answer ({err}): stop and report, never crawl without it")
            sys.exit(2)
        print(f"NOT_MANAGED {err}")
        return
    if not live:
        print("ERROR ARTEX_CRAWL_PROXY is set but ARTEX_CRAWL_SESSION is not: stop and report")
        sys.exit(2)
    run_id, out, perr = managed_paths(ident)
    if perr:
        print(f"ERROR {perr}: stop and report")
        sys.exit(2)
    allow = ",".join(ident.get("write_allow") or [])
    methods = ",".join(ident.get("allowed_methods") or []) or "?"
    auth = "required" if os.environ.get("ARTEX_CRAWL_PROXY_AUTH_REQUIRED") == "1" else "none"
    print(f"MANAGED session={live} proxy={os.environ['ARTEX_CRAWL_PROXY']} proxy_auth={auth} "
          f"account={ident.get('account_tag')} role={ident.get('role_tag')} "
          f"target={ident.get('target_url')} project={ident.get('project_id')} "
          f"write_policy={ident.get('write_policy', 'read_only')} "
          f"methods={methods} write_allow={allow or '-'}")
    print(f"RUN_ID={run_id}")
    print(f"OUT={out}")
    for rank, role, phase, state in managed_peers(ident, out):
        print(f"PEER rank={rank} role={role} phase={phase} state={state}")
    state = os.path.join(out, "state.json")
    if not os.path.exists(state):
        print("FRESH no state.json yet: run Setup (section 2)")
        return
    try:
        with open(state) as f:
            meta = json.load(f).get("meta", {})
    except (OSError, ValueError):
        meta = {}
    idle = time.time() - float(meta.get("session_ts") or 0)
    if meta.get("session") not in (None, live) and meta.get("phase") != "done" and idle < DRIVER_IDLE_SECS:
        print(f"BUSY worker session {meta.get('session')} drove this ledger {int(idle)}s ago: another "
              f"worker is crawling this account. Do NOT open or use a browser; end this intent and "
              f"report: api-recon already running in {meta.get('session')}.")
        return
    print("RESUME state.json exists: do NOT init again (see SKILL.md 1.1)")


def cmd_pw(args):
    """playwright-cli with the ledger's env (Chromium, managed proxy) and session name."""
    argv = list(args.argv)
    if argv and argv[0] == "--":
        argv = argv[1:]
    if not argv:
        die("usage: pw -- <playwright-cli args>")
    session = os.environ.get("ARTEX_CRAWL_SESSION") or args.session
    if not session:
        state = os.path.join(os.path.abspath(args.out), "state.json")
        try:
            with open(state) as f:
                session = json.load(f)["meta"]["session"]
        except (OSError, ValueError, KeyError):
            die("no session: set ARTEX_CRAWL_SESSION or run init first")
    env = pw_env()
    cmd = ["playwright-cli", f"-s={session}", *pw_argv(argv, env)]
    if argv[0] in POINTER_CMDS or argv[0] in LOAD_CMDS:
        rc = pw_with_overlay_guard(session, argv, cmd, env)
        sys.exit(rc)
    try:
        p = subprocess.run(cmd, env=env)
    except FileNotFoundError:
        die("playwright-cli not found in PATH")
    if argv[0] == "close" and env.get("TMPDIR") and env.get("ARTEX_CRAWL_PROXY"):
        try:  # the private proxy config lives only as long as the browser
            os.unlink(os.path.join(env["TMPDIR"], PROXY_CONFIG_NAME))
        except OSError:
            pass
    sys.exit(p.returncode)


POINTER_CMDS = ("click", "dblclick", "hover", "check", "uncheck", "select", "fill", "type", "drag")
LOAD_CMDS = ("open", "goto", "reload")
INTERCEPT_RE = re.compile(r"intercepts pointer events", re.I)
ARIA_REF_ARG_RE = re.compile(r"f?\d*e\d+")


def _run_echo(cmd, env):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    except FileNotFoundError:
        die("playwright-cli not found in PATH")
    out = (p.stdout or "") + (p.stderr or "")
    sys.stdout.write(out)
    sys.stdout.flush()
    return p.returncode, out


def pw_with_overlay_guard(session, argv, cmd, env):
    """Run a browser command; deal with modal overlays (welcome/tour dialogs) for the agent:
    - after open/goto/reload, close a dialog that the page load opened;
    - a click/fill blocked because an overlay 'intercepts pointer events' closes the
      overlay with its own close button and is retried once."""
    rc, out = _run_echo(cmd, env)
    if argv[0] in LOAD_CMDS:
        if rc == 0:
            time.sleep(1.0)
            closed = dismiss_overlays(session)
            if closed:
                print(f"OVERLAY closed after load: {', '.join(closed)}. Refs above are stale: take a new snapshot.")
        return rc
    if rc != 0 and INTERCEPT_RE.search(out or ""):
        closed = dismiss_overlays(session)
        if not closed:
            print("OVERLAY blocks the click but no modal dialog with a close button was found: "
                  "take a snapshot and close it yourself (never with Escape if it has a close button).")
            return rc
        ref = argv[1] if len(argv) > 1 and ARIA_REF_ARG_RE.fullmatch(argv[1]) else None
        if ref:
            _, vis = pw(session, "eval", "el => !!(el.isConnected && el.getClientRects().length)", ref)
            mres = re.search(r"###\s*Result\s*\n(.*?)(?:\n###\s|\Z)", vis or "", re.S)
            if mres and mres.group(1).strip() == "false":
                print(f"OVERLAY closed: {', '.join(closed)}. The target {ref} belonged to the overlay and is "
                      f"gone with it: nothing to retry. Take a new snapshot.")
                return 0
        print(f"OVERLAY closed: {', '.join(closed)}; retrying `{argv[0]}` once")
        rc, out = _run_echo(cmd, env)
        if rc != 0:
            print("Retry failed: take a new snapshot (the overlay may have been the target, or refs changed).")
    return rc


def _pw_raw(cmd, timeout):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=pw_env())
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, "playwright-cli not found in PATH"
    except subprocess.TimeoutExpired:
        return 124, "timeout"


FILE_CHOOSER_RE = re.compile(r"blocked by an open File chooser|\[File chooser\]", re.I)


def pw(session, *argv, timeout=60):
    cmd = ["playwright-cli", f"-s={session}", *pw_argv(argv, pw_env())]
    rc, out = _pw_raw(cmd, timeout)
    if argv and argv[0] != "upload" and FILE_CHOOSER_RE.search(out or ""):
        # a click opened a native file chooser: every later browser command is blocked until it is
        # answered. Answer it with a harmless test image so the crawl can go on (and the upload
        # endpoint gets exercised); then repeat the command.
        png = upload_files()[0]
        _pw_raw(["playwright-cli", f"-s={session}", "upload", png], timeout)
        try:
            with open(os.path.join(UPLOAD_DIR or "/tmp", "file_chooser.log"), "a") as fh:
                fh.write(f"{now()} answered file chooser with {png} before: {' '.join(argv)[:80]}\n")
        except Exception:
            pass
        rc, out = _pw_raw(cmd, timeout)
    return rc, out


def dialog_open(text):
    return bool(re.search(r"modal state|dialog with message|\"(alert|confirm|prompt|beforeunload)\" dialog",
                          text, re.I))


def current_url(session):
    rc, out = pw(session, "eval", "location.href")
    m = re.search(r"https?://[^\s\"'\\]+", out)
    return m.group(0) if m else None


def take_snapshot(session, path):
    rc, out = pw(session, "snapshot", "--boxes", f"--filename={path}")
    if rc != 0 or not os.path.exists(path):
        rc, out = pw(session, "snapshot", f"--filename={path}")
    return os.path.exists(path), out


# A modal overlay (welcome dialog, tour, newsletter pop-up) that is open right after a page
# load blocks clicks behind it and hides the rest of the page from the accessibility
# snapshot. Close it with its OWN close/dismiss button: pressing Escape usually closes it
# without the app remembering, so it comes back on every reload. Two passes: clear
# "close" words first, then neutral acknowledgements (never anything else).
OVERLAY_JS = (
    "(() => { const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);"
    " return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };"
    " const dl = [...document.querySelectorAll('[aria-modal=\"true\"],[role=dialog],[role=alertdialog],dialog[open]')]"
    ".filter(vis); if (!dl.length) return [0, ''];"
    " const strong = /(^|\\b)(close|dismiss|no thanks|not now|maybe later|later|skip|đóng|bỏ qua|để sau)(\\b|$)|^\\s*[×✕✖xX]\\s*$/i;"
    " const weak = /^\\s*(ok|okay|got it|understood|continue|đã hiểu)\\s*!?\\s*$/i;"
    " for (const rx of [strong, weak]) { for (const d of dl) {"
    " for (const b of [...d.querySelectorAll('button,[role=button],a[href=\"#\"],a:not([href])')].filter(vis)) {"
    " const label = [b.getAttribute('aria-label'), b.getAttribute('title'), (b.innerText || '').trim()]"
    ".filter(Boolean).join(' ').replace(/\\s+/g, ' ').slice(0, 60);"
    " if (label && rx.test(label)) { b.click(); return [dl.length, label]; } } } }"
    " return [dl.length, '']; })()")


def dismiss_overlays(session, settle=1.0, rounds=3):
    """Close modal overlays that cover the page. Returns the labels clicked
    ('Escape' when an overlay had no recognisable close button)."""
    done = []
    for _ in range(rounds):
        rc, out = pw(session, "eval", OVERLAY_JS)
        res = extract_json_array(out or "")
        if not isinstance(res, list) or len(res) < 2 or not res[0]:
            break
        if res[1]:
            done.append(str(res[1]))
        else:
            pw(session, "press", "Escape")
            done.append("Escape")
        time.sleep(max(0.8, settle))
        if done[-1] == "Escape" and len(done) > 1 and done[-2] == "Escape":
            break                               # Escape does not close it: give up quietly
    return done


AUTH_KEY_RE = re.compile(r"(token|auth|session|jwt|sid|access|bearer|login|user)", re.I)
STORAGE_JS = ("(() => { const k=[]; try { k.push(...Object.keys(localStorage)); } catch(e) {} "
              "try { k.push(...Object.keys(sessionStorage)); } catch(e) {} "
              "try { k.push(...document.cookie.split(';').map(c => c.split('=')[0].trim())); } catch(e) {} "
              "return k.filter(Boolean); })()")


def storage_keys(session):
    rc, out = pw(session, "eval", STORAGE_JS)
    ks = extract_json_array(out or "")
    return [k for k in ks if isinstance(k, str)] if isinstance(ks, list) else None


def auth_ok(S, snapshot_path, url, session=None):
    """Logged in? 1) login page URL -> no. 2) auth marker visible -> yes.
    3) marker not visible (closed menu, overlay): the auth keys recorded in browser storage
    at init decide. 4) no storage keys known: the marker decides (classic)."""
    m = S.m
    if url and m["login_url_re"] and re.search(m["login_url_re"], url, re.I):
        return False
    els = None
    if m["auth_marker"]:
        els = parse_snapshot(open(snapshot_path, encoding="utf-8", errors="replace").read())
        rx = re.compile(m["auth_marker"], re.I)
        if any(rx.search(e["name"] or "") for e in els):
            return True
    keys = m.get("auth_storage") or []
    if keys:
        cur = storage_keys(session or m.get("session"))
        if cur is not None:
            return any(k in cur for k in keys)
    if m["auth_marker"] and m.get("auth_marker_visible", True):
        return False
    # no usable signal: a visible password field means we are looking at a login form
    els = els if els is not None else parse_snapshot(
        open(snapshot_path, encoding="utf-8", errors="replace").read())
    return not any(e["role"] == "textbox" and re.search(r"pass", e["name"] or "", re.I) for e in els)


def read_json_file(path):
    try:
        raw = open(path, encoding="utf-8", errors="replace").read()
        return json.loads(raw)
    except Exception:
        return None


def process_writes(out, session, parsed, aid):
    """Ownership bookkeeping for the requests of one action. Returns printable lines."""
    S = Store(out)
    with S.locked(write=False) as S0:
        g = S0.d.get("guard", {})
        mode = g.get("mode") if g.get("status") == "verified" else "normal"
        free = S0.m.get("destructive") == "free"
        pairs = owned_pairs(S0.d)
        marker = f"swtest-{S0.m['run_id']}".lower()
    lines, adds, deletes, blocked, violations = [], [], [], [], []
    body_params = {}
    bdir = os.path.join(out, "bodies")
    os.makedirs(bdir, exist_ok=True)
    for r in parsed:
        meth, code = r["method"], r["code"]
        if meth in ("GET", "HEAD", "OPTIONS") and not DESTR_PATH_RE.search(urlsplit(r["url"]).path):
            continue
        ok2 = isinstance(code, int) and 200 <= code < 300
        redir = isinstance(code, int) and 300 <= code < 400 and code != 304
        reqb = respb = None
        if meth in ("POST", "PUT", "PATCH"):
            p = os.path.join(bdir, f"{aid or 'root'}_{r['idx']}_req.json")
            pw(session, "request-body", r["idx"], f"--filename={p}")
            reqb = read_json_file(p)
            reqtext = open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""
            bparams = param_names(reqtext)
            if bparams:
                body_params.setdefault(r["key"], set()).update(bparams)
        else:
            reqtext = ""
        if ok2 or code == 409:
            p = os.path.join(bdir, f"{aid or 'root'}_{r['idx']}_resp.json")
            pw(session, "response-body", r["idx"], f"--filename={p}")
            respb = read_json_file(p)
            resptext = open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""
        else:
            resptext = ""
        loc = ""
        if redir and meth != "GET":
            # server-rendered apps answer a form POST with 302 + Location (the new record's page)
            p = os.path.join(bdir, f"{aid or 'root'}_{r['idx']}_head.txt")
            pw(session, "request", r["idx"], f"--filename={p}")
            if os.path.exists(p):
                mm = LOCATION_RE.search(open(p, encoding="utf-8", errors="replace").read())
                loc = mm.group(1) if mm else ""
        bids = body_ids(reqb) if reqb is not None else []
        # 1) blocked by our guard
        if code == 409 and "swtest_guard" in resptext:
            blocked.append(r)
            continue
        if not (ok2 or redir):
            continue
        # 2) audit: a write that reached the server on data we do not own
        watched, allowed = write_decision(meth, r["url"], bids, mode, pairs)
        if watched and not allowed and not free:
            violations.append(r)
        # 3) deletions of our data
        if meth == "DELETE":
            deletes.append(r)
        # 4) creations: POST 2xx with an id, or PUT/PATCH 2xx carrying our marker
        if AUTH_PATH_RE.search(urlsplit(r["url"]).path):
            continue
        if meth == "POST" or (meth in ("PUT", "PATCH") and marker in reqtext.lower()):
            ids = body_ids(respb) if respb is not None else []
            if ids:
                adds.append((r, ids[:5], marker in reqtext.lower(), None))
            elif meth == "POST" and loc:
                for noun, i in location_pairs(loc, r["url"])[:5]:
                    adds.append((r, [i], marker in reqtext.lower(), noun))
    with S.locked() as S1:
        d = S1.d
        d.setdefault("owned", [])
        changed = False
        for k, ps in body_params.items():
            api = d["apis"].get(k)
            if api is not None:
                api["params"] = sorted(set(api.get("params") or []) | ps)[:60]
        a = d["actions"].get(aid) if aid else None
        for r, ids, has_marker, noun_hint in adds:
            noun = noun_hint or noun_of(r["tp"])
            for i in ids:
                if any(o["noun"] == noun and str(o["id"]) == str(i) for o in d["owned"]):
                    continue
                d["owned"].append({"noun": noun, "id": str(i), "created_by": r["key"], "action": aid,
                                   "role": S1.m["role"], "marker": has_marker, "ts": now(), "deleted": False})
                changed = True
                lines.append(f"  OWNED + {noun}#{i} (created by {r['key']})")
        for r in deletes:
            segs = [s for s in urlsplit(r["url"]).path.split("/") if s]
            for o in d["owned"]:
                low = [s.lower() for s in segs]
                if o["noun"] in low and o["id"] in segs[low.index(o["noun"]) + 1:]:
                    o["deleted"] = True; changed = True
                    lines.append(f"  OWNED - {o['noun']}#{o['id']} deleted")
        for r in blocked:
            api = d["apis"].get(r["key"])
            if api:
                api["guard_blocked"] = True
            lines.append(f"  BLOCKED {r['method']} {r['url']} (not created by this run; endpoint recorded, not executed)")
            S1.log_issue(aid, "skipped_not_owned", f"write blocked by browser guard: {r['method']} {r['url']}")
            S1.event("guard_blocked", action=aid, method=r["method"], url=r["url"])
        for r in violations:
            lines.append(f"  !!! OWNERSHIP_VIOLATION {r['method']} {r['url']} [{r['code']}] reached the server "
                         f"on data not created by this run. All further delete/edit actions are disabled.")
            S1.log_issue(aid, "ownership_violation", f"{r['method']} {r['url']} [{r['code']}]")
            S1.event("ownership_violation", action=aid, method=r["method"], url=r["url"], code=r["code"])
            S1.m["destructive"] = "skip"
            S1.m["violations"] = S1.m.get("violations", 0) + 1
            for x in list(d["late"]):
                b = d["actions"][x]
                if b["status"] == "deferred_late":
                    b["status"] = "skipped"; b["reason"] = "skipped_destructive"
            d["late"] = []
        if changed:
            d["owned_ver"] = d.get("owned_ver", 0) + 1
            save_new(os.path.join(S1.out, "owned_resources.json"),
                     {"run_id": S1.m["run_id"], "role": S1.m["role"], "items": d["owned"]})
    if changed:
        st, _ = guard_sync(out)
        if st == "failed":
            lines.append("  ! guard re-install failed: ownership is now checked by `owncheck` only")
    return lines


def cmd_harvest(args):
    """After an action: settle, capture APIs, detect URL/screen, register the screen."""
    S = Store(args.out)
    with S.locked(write=False) as S0:
        session, settle, out = S0.m["session"], S0.m["settle"], S0.out
        scope_re = "|".join(re.escape(s.replace("*.", "")) for s in S0.m["scope"])
    time.sleep(args.settle if args.settle is not None else settle)
    lines = []
    # 1) requests since the last clear
    rc, reqs = pw(session, "requests", f"--filter={scope_re}")
    if re.search(r"static requests? (are )?not shown", reqs, re.I):
        # newer playwright-cli hides page navigations (form POST + 302, links) as "static";
        # in server-rendered apps those ARE the API. Assets are dropped by STATIC_EXT_RE.
        rc2, reqs2 = pw(session, "requests", "--static", f"--filter={scope_re}")
        if rc2 == 0 and any(REQ_LINE_RE.match(x) for x in (reqs2 or "").splitlines()):
            reqs = reqs2
    if dialog_open(reqs):
        print("DIALOG_OPEN a browser dialog blocks the page. Accept it only in the late phase "
              "for the intended action; otherwise `playwright-cli dialog-dismiss`, then re-run harvest.")
        return
    reqfile = os.path.join(out, "tmp", "requests.txt")
    open(reqfile, "w").write(reqs)
    calls, parsed = [], []
    with S.locked() as S:
        new, total, s401, s5xx = record_requests(S, reqs, args.action, calls, parsed)
    for idx, key, code, f in new:
        pw(session, "request", idx, f"--filename={os.path.join(out, f)}")
        lines.append(f"  + NEW {key} [{code}]")
    own_lines = process_writes(out, session, parsed, args.action)
    # every write call of this action (new or already known) -> lets the agent see
    # whether data was created/consumed (produce / consume)
    newkeys = {f"{k} [{c}]" for _, k, c, _ in new}
    for c in dict.fromkeys(calls):
        if not c.startswith("GET ") and c not in newkeys:
            lines.append(f"  = {c}")
    pw(session, "requests", "--clear")
    # 2) where are we?
    url = current_url(session)
    if not url:
        print("ERROR could not read location.href; check the browser session (`playwright-cli list`).")
        return
    with S.locked(write=False) as S1:
        in_scope = host_in_scope(urlsplit(url).netloc, S1.m["scope"])
    if not in_scope:
        pw(session, "go-back")
        time.sleep(settle)
        with S.locked() as S:
            if args.action and args.action in S.d["actions"]:
                a = S.d["actions"][args.action]
                a["status"] = "skipped"; a["reason"] = "out_of_scope"
                S.log_issue(args.action, "out_of_scope", f"navigated to {url}; went back")
        url = current_url(session) or url
        lines.append(f"  ! left scope ({url}); went back")
    # 3) snapshot + register
    snap = os.path.join(out, "snaps", f"{args.action or 'root'}.yaml")
    ok, snapout = take_snapshot(session, snap)
    if not ok:
        print("ERROR snapshot failed: " + snapout[:300])
        return
    cur = os.path.join(out, "snaps", "current.yaml")
    with open(snap, encoding="utf-8", errors="replace") as fsrc, open(cur, "w", encoding="utf-8") as fdst:
        fdst.write(fsrc.read())
    with S.locked() as S:
        act = S.d["actions"].get(args.action) if args.action else None
        ended = bool(act and act.get("terminal_last") and LOGOUT_RE.search(act.get("name") or ""))
        if ended and not S.m.get("logged_out"):
            S.m["logged_out"] = True
            S.m["logged_out_ts"] = now()
            S.event("logged_out", action=args.action)
        res, sid, info = observe_core(S, url, snap, args.action if args.action else None)
        anon = bool(S.m.get("logged_out"))
        authed = True if anon else auth_ok(S, snap, url, session)
    # 4a) form inventory (cheap; forms can appear on SAME screens too, e.g. dialogs)
    if sid and not args.no_dom_scan:
        rc, fout = pw(session, "eval", FORMS_JS)
        items = extract_json_array(fout or "")
        if items:
            with S.locked() as Sf:
                nf = record_forms(Sf, items, sid)
            if nf:
                lines.append(f"  FORMS +{nf} form endpoint(s) inventoried on {sid}")
    # 4) DOM scan for hidden/disabled controls on NEW screens
    if res == "NEW" and not args.no_dom_scan:
        rc, scan = pw(session, "eval", DOM_SCAN_JS)
        scanfile = os.path.join(out, "tmp", f"domscan_{sid}.json")
        open(scanfile, "w").write(scan)
        ns = argparse.Namespace(out=out, state=sid, file=scanfile)
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                cmd_hidden(ns)
            except SystemExit:
                pass
        info["dom_scan"] = buf.getvalue().strip()
    print(f"RESULT {res} {sid or '-'} url={url}")
    print(f"INFO {json.dumps(info, ensure_ascii=False)}")
    print(f"APIS requests={total} new={len(new)}" + (f" 401x{s401}" if s401 else "") + (f" 5xx x{s5xx}" if s5xx else ""))
    if args.action and total == 0:
        with S.locked(write=False) as S2:
            ka = (S2.d["actions"].get(args.action) or {}).get("kind")
        if ka in ("submit", "modify", "destructive", "bulk", "flow"):
            print(f"WARN_NO_REQUEST {args.action} ({ka}) produced no request. Did the click really happen? "
                  "Check the screen (validation message, closed dialog, element not clicked). Fix and `retry`, "
                  "or `fail` with the right reason. Do NOT report it as done if nothing was sent.")
    for l in lines + own_lines:
        print(l)
    if ended:
        print("SESSION ENDED (final logout, expected). Do NOT relogin: continue with `next` (logged-out sweep).")
    elif anon:
        print("SESSION ANON (logged out on purpose). Do NOT relogin; continue with `next`.")
    else:
        print("SESSION " + ("OK" if authed else "LOST -> run `session --event lost --action <A>` then `relogin`"))
    print(f"SNAPSHOT {cur}")


def cmd_restore(args):
    S = Store(args.out)
    with S.locked(write=False) as S0:
        if args.to not in S0.d["states"]:
            die(f"unknown state {args.to}")
        plan = restore_plan(S0, args.to)
        session, settle, out = S0.m["session"], S0.m["settle"], S0.out
    cur = os.path.join(out, "snaps", "current.yaml")
    before = current_url(session) or ""
    pw(session, "press", "Escape")          # close an open drawer / menu / dialog first
    pw(session, "goto", plan["anchor_url"])
    if before and urlsplit(before)._replace(fragment="").geturl() == \
            urlsplit(plan["anchor_url"])._replace(fragment="").geturl():
        # same document (single-page app, only the #route differs or nothing changed):
        # goto does not reload, so open panels and stale views would survive. Reload.
        pw(session, "reload")
    time.sleep(settle * 1.5)
    closed = dismiss_overlays(session, settle)
    pw(session, "requests", "--clear")
    for step in plan["replay"]:
        take_snapshot(session, cur)
        with S.locked(write=False) as S1:
            a = S1.d["actions"][step]
            el, _ = find_element(parse_snapshot(open(cur, encoding="utf-8", errors="replace").read()), a)
        if not el:                          # menus/drawers animate: look once more
            time.sleep(max(1.5, settle * 2))
            take_snapshot(session, cur)
            el, _ = find_element(parse_snapshot(open(cur, encoding="utf-8", errors="replace").read()), a)
        if not el:
            print(f"MISMATCH replay step {step} ({a['role']} \"{a['name']}\") not found. "
                  f"Try `relogin` and restore again; if it still fails: fail <A> --reason restore_failed")
            return
        pw(session, "click", el["ref"])
        time.sleep(settle)
        pw(session, "requests", "--clear")
    take_snapshot(session, cur)
    url = current_url(session) or plan["anchor_url"]
    # single-page apps render after the URL changes: if the target control is not there yet, give
    # the page one more settle period before comparing
    with S.locked(write=False) as Sw:
        want = Sw.d["actions"].get(args.action) if args.action else None
        same_tpl = url_tpl(url) == Sw.d["states"][plan["target"]]["url_tpl"]
    el0 = None
    if want and same_tpl:
        el0, _ = find_element(parse_snapshot(open(cur, encoding="utf-8", errors="replace").read()), want)
    if not same_tpl or (want and not el0):      # navigation or rendering not finished yet
        time.sleep(max(1.5, settle * 2))
        take_snapshot(session, cur)
        url = current_url(session) or url
    with S.locked() as S2:
        st = S2.d["states"][plan["target"]]
        toks = {token(e, url) for e in parse_snapshot(open(cur, encoding="utf-8", errors="replace").read())}
        j = jaccard(toks, st["tokens"])
        ok = (url_tpl(url) == st["url_tpl"] and j >= 0.85) or j >= 0.93
        how = "MATCH"
        if not ok and args.action and args.action in S2.d["actions"] and url_tpl(url) == st["url_tpl"]:
            # data on the page changed since the first visit (new rows, open panel...):
            # accept if we are on the same address and the control we need is there
            el, _ = find_element(parse_snapshot(open(cur, encoding="utf-8", errors="replace").read()),
                                 S2.d["actions"][args.action])
            if el:
                ok, how = True, "MATCH_BY_ELEMENT"
        refreshed = 0
        if ok:
            S2.d["at"] = args.to
            tsid = S2.d["states"][args.to].get("alias_of") or args.to
            refreshed = refresh_state(S2, tsid, url,
                                      parse_snapshot(open(cur, encoding="utf-8", errors="replace").read()))
        authed = True if S2.m.get("logged_out") else auth_ok(S2, cur, url, session)
    if not authed:
        print("SESSION_LOST during restore -> `session --event lost`, `relogin`, then `restore` again")
        return
    if closed:
        print(f"OVERLAY closed after load: {', '.join(closed)}")
        if "Escape" not in closed:
            persist_overlay_dismissal(session, out)
    if refreshed:
        print(f"NOTE {refreshed} new control(s) appeared on this screen and were added to the crawl")
    print(f"{how if ok else 'MISMATCH'} {args.to} similarity={j:.2f} via anchor {plan['anchor_state']} "
          f"+ {len(plan['replay'])} replay step(s). SNAPSHOT {cur}")


def persist_overlay_dismissal(session, out):
    """The app usually remembers a dismissed overlay in a cookie or storage entry: save the
    logged-in browser state again so `relogin` does not bring the overlay back."""
    auth = os.path.join(out, "auth.json")
    if os.path.exists(auth):
        pw(session, "state-save", auth)


def overlay_session(args):
    try:
        with Store(args.out).locked(write=False) as S0:
            return S0.m["session"], S0.m["settle"]
    except SystemExit:
        return (os.environ.get("ARTEX_CRAWL_SESSION") or "default"), 1.0


def cmd_overlay(args):
    """Close a modal overlay that blocks the page (click intercepted, snapshot shows only a dialog)."""
    session, settle = overlay_session(args)
    closed = dismiss_overlays(session, settle)
    if not closed:
        print("NO_OVERLAY no modal dialog is open")
        return
    print(f"OVERLAY closed: {', '.join(closed)}")
    if os.path.exists(os.path.join(os.path.abspath(args.out), "state.json")):
        take_snapshot(session, os.path.join(os.path.abspath(args.out), "snaps", "current.yaml"))
        if "Escape" not in closed:
            persist_overlay_dismissal(session, os.path.abspath(args.out))
        print("snaps/current.yaml refreshed; take new refs from it")


def cmd_step(args):
    """Loop steps 1-3 in one call: next -> (relogin) -> restore or direct -> fresh locate."""
    buf = io.StringIO()
    with redirect_stdout(buf):
        cmd_next(argparse.Namespace(out=args.out, at=None))
    line = buf.getvalue().strip()
    print(f"NEXT {line}")
    try:
        nx = json.loads(line.splitlines()[-1])
    except (ValueError, IndexError):
        return
    if nx.get("cmd") != "ACT":
        return
    act = nx["action"]
    with Store(args.out).locked(write=False) as S0:
        session, settle, out = S0.m["session"], S0.m["settle"], S0.out
    cur = os.path.join(out, "snaps", "current.yaml")
    if "RELOGIN_FIRST" in (nx.get("flags") or []):
        print("RELOGIN", end=" ")
        cmd_relogin(argparse.Namespace(out=args.out))
    if not nx.get("at_ok"):
        if nx.get("direct"):
            pw(session, "goto", nx["direct"])
            time.sleep(settle)
            print(f"DIRECT opened {nx['direct']}: skip execute, run `CS harvest --action {act}` now")
            return
        print("RESTORE", end=" ")
        cmd_restore(argparse.Namespace(out=args.out, to=nx["state"], action=act))
    else:
        take_snapshot(session, cur)             # the page may have changed since the last harvest
    print("LOCATE", end=" ")
    buf = io.StringIO()
    with redirect_stdout(buf):
        cmd_locate(argparse.Namespace(out=args.out, action=act, snapshot=cur))
    loc = buf.getvalue().strip()
    if loc.startswith("NOTFOUND") and nx.get("at_ok"):
        loc += (f"  (page drifted from {nx['state']}? `CS restore --to {nx['state']} --action {act}`"
                f" then `CS locate`; otherwise diagnose per section 5)")
    print(loc)


AUTO_KINDS = ("click", "nav", "paginate")
AUTO_STOP_RE = re.compile(r"^(SESSION (LOST|ENDED|ANON)|ERROR|DIALOG_OPEN|WARN_NO_REQUEST)", re.M)


def _captured(fn, ns):
    """Run a ledger command, capture its stdout; on die() print what it said and stop."""
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            fn(ns)
    except SystemExit:
        sys.stdout.write(buf.getvalue())
        raise
    return buf.getvalue().strip()


def auto_blocker(S, nx):
    """Why an action needs the agent's judgment (None = the autopilot may run it)."""
    a = S.d["actions"].get(nx.get("action")) or {}
    if nx.get("kind") not in AUTO_KINDS:
        return f"kind {nx.get('kind')}"
    if nx.get("hint"):
        return "has a hint: " + nx["hint"][:80]
    if set(nx.get("flags") or []) - {"RELOGIN_FIRST"}:
        return "flags " + ",".join(nx["flags"])
    if nx.get("flow") or a.get("flow"):
        return "inside a flow"
    st = S.d["states"].get(a.get("state")) or {}
    parent = S.d["actions"].get(st.get("parent_action") or "") or {}
    if parent.get("kind") == "low":
        return "screen opened by a low-value control (language/theme menu)"
    return None


def cmd_auto(args):
    """Autopilot for plain clicks and links: next -> restore/direct -> locate -> click ->
    harvest, repeated, with no agent turn in between. Hands the action back (`HANDOFF`)
    as soon as anything needs judgment: forms, flows, edits/deletes, hints, NOTFOUND,
    MISMATCH, a lost session, a dialog. Then the agent continues exactly like after
    `CS step` and runs `CS auto` again when that action is harvested."""
    done = 0
    while done < args.max:
        line = _captured(cmd_next, argparse.Namespace(out=args.out, at=None))
        try:
            nx = json.loads(line.splitlines()[-1])
        except (ValueError, IndexError):
            print(f"NEXT {line}")
            return
        if nx.get("cmd") != "ACT":
            print(f"NEXT {line}")
            print(f"AUTO stopped after {done} action(s): next is {nx.get('cmd')}.")
            return
        act = nx["action"]
        with Store(args.out).locked(write=False) as S0:
            why = auto_blocker(S0, nx)
            session, settle, out = S0.m["session"], S0.m["settle"], S0.out
        cur = os.path.join(out, "snaps", "current.yaml")

        def handoff(reason, extra=""):
            print(f"NEXT {line}")
            if extra:
                print(extra)
            print(f"HANDOFF {act} after {done} auto action(s): {reason}. This action is yours: "
                  f"continue from the loop step that matches the output above (execute, then "
                  f"`CS harvest --action {act}`), then run `CS auto` again.")

        if why:
            # same output as `CS step`, so the agent goes straight to execute
            if "RELOGIN_FIRST" in (nx.get("flags") or []):
                print("RELOGIN " + _captured(cmd_relogin, argparse.Namespace(out=args.out)))
            if not nx.get("at_ok"):
                if nx.get("direct"):
                    pw(session, "goto", nx["direct"])
                    time.sleep(settle)
                    closed = dismiss_overlays(session, settle)
                    handoff(why, f"DIRECT opened {nx['direct']}" + (f" (OVERLAY closed: {', '.join(closed)})" if closed else "")
                            + f": skip execute, run `CS harvest --action {act}` now")
                    return
                r = _captured(cmd_restore, argparse.Namespace(out=args.out, to=nx["state"], action=act))
                if not r.startswith("MATCH"):
                    handoff(why, "RESTORE " + r)
                    return
            else:
                take_snapshot(session, cur)
            handoff(why, "LOCATE " + _captured(cmd_locate, argparse.Namespace(out=args.out, action=act, snapshot=cur)))
            return
        if "RELOGIN_FIRST" in (nx.get("flags") or []):
            r = _captured(cmd_relogin, argparse.Namespace(out=args.out))
            if not r.startswith("RESTORED"):
                handoff("relogin did not restore the session", "RELOGIN " + r)
                return
        if not nx.get("at_ok") and nx.get("direct"):
            pw(session, "goto", nx["direct"])
            time.sleep(settle)
            dismiss_overlays(session, settle)
            how = "direct"
        else:
            if not nx.get("at_ok"):
                r = _captured(cmd_restore, argparse.Namespace(out=args.out, to=nx["state"], action=act))
                if not r.startswith("MATCH"):
                    handoff("restore did not match", "RESTORE " + r)
                    return
            else:
                take_snapshot(session, cur)
            loc = _captured(cmd_locate, argparse.Namespace(out=args.out, action=act, snapshot=cur))
            first = loc.splitlines()[0] if loc else ""
            mref = re.match(r"REF (\S+)(?: candidates=\d+)?$", first)
            if not mref:
                handoff("locate did not give a clickable ref", "LOCATE " + loc)
                return
            ref = mref.group(1)
            rc, res = pw(session, "click", ref)
            if rc != 0 and INTERCEPT_RE.search(res or ""):
                if dismiss_overlays(session, settle):
                    rc, res = pw(session, "click", ref)
            if rc != 0:
                tail = " ".join((res or "").split())[:300]
                handoff("the click failed", f"LOCATE REF {ref}\nCLICK_FAILED {tail}")
                return
            how = f"click {ref}"
        h = _captured(cmd_harvest, argparse.Namespace(out=args.out, action=act, settle=None, no_dom_scan=False))
        done += 1
        res_line = next((l for l in h.splitlines() if l.startswith("RESULT")), "RESULT ?")
        new_apis = [l.strip() for l in h.splitlines() if l.strip().startswith("+ NEW")]
        print(f"AUTO {act} {nx.get('kind')} {nx.get('role')} \"{(nx.get('name') or '')[:50]}\" ({how}) -> "
              f"{res_line[7:]}" + (f" | {'; '.join(x[6:] for x in new_apis)}" if new_apis else ""))
        if AUTO_STOP_RE.search(h):
            print(h)
            print(f"AUTO stopped after {done} action(s): react to the harvest output above "
                  f"(SKILL.md 3.2), then run `CS auto` again.")
            return
    print(f"AUTO paused after {done} action(s) (--max {args.max}): run `CS auto` again.")


def cmd_relogin(args):
    S = Store(args.out)
    with S.locked(write=False) as S0:
        session, settle, out, target = S0.m["session"], S0.m["settle"], S0.out, S0.m["target"]
    auth = os.path.join(out, "auth.json")
    if not os.path.exists(auth):
        print("NEED_LOGIN no auth.json yet: log in through the UI, then `playwright-cli -s=... state-save "
              f"{auth}`")
        return
    pw(session, "state-load", auth)
    pw(session, "goto", target)
    time.sleep(settle * 1.5)
    closed = dismiss_overlays(session, settle)
    if closed:
        print(f"OVERLAY closed after load: {', '.join(closed)}")
    cur = os.path.join(out, "snaps", "current.yaml")
    take_snapshot(session, cur)
    url = current_url(session) or target
    pw(session, "requests", "--clear")
    with S.locked() as S1:
        ok = auth_ok(S1, cur, url, session)
        S1.d["at"] = None
        if ok:
            S1.d["counters"]["relogin_ok"] += 1
            S1.event("session_restored", how="state-load")
    if ok and closed and "Escape" not in closed:
        persist_overlay_dismissal(session, out)
    guard_sync(out, force=True)  # the write guard must survive a re-login
    print("RESTORED (state-load). Continue with `next`." if ok else
          "NEED_LOGIN saved state is no longer valid: log in through the UI with ACCOUNT, "
          f"then `playwright-cli -s={session} state-save {auth}` and `session --event restored`.")


def cmd_authcheck(args):
    S = Store(args.out)
    with S.locked(write=False) as S:
        print("AUTHED" if auth_ok(S, args.snapshot, args.url) else "NOT_AUTHED")


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------
def build_inventory(d, m):
    """Captured endpoints + forms never submitted + links never requested, one row per endpoint."""
    forms = d.get("forms", {})
    form_by_mt = {}
    for k, f in forms.items():
        form_by_mt.setdefault((f["method"], f["path_template"]), f)
    rows, have = [], set()

    def seen_on(aid, sid=None):
        a = d["actions"].get(aid) if aid else None
        st = d["states"].get(a["state"] if a else sid) or {}
        lab = f"{a['role']}: {(a['name'] or '')[:40]}" if a else "page load / login"
        return f"{lab} @ {st.get('url', '')}"

    for k, v in sorted(d["apis"].items(), key=lambda kv: (kv[1]["path_template"], kv[1]["method"])):
        f = form_by_mt.get((v["method"], v["path_template"]))
        params = sorted(set(v.get("params") or []) | set((f or {}).get("params") or []))
        src = "blocked-not-executed" if v.get("guard_blocked") and not any(
            isinstance(c, int) and c < 400 for c in v["statuses"]) else v["source"]
        rows.append({"key": k, "method": v["method"], "path": v["path_template"], "params": params,
                     "hidden": (f or {}).get("hidden") or [], "status": ",".join(map(str, v["statuses"])),
                     "source": src, "count": v["count"], "seen_on": seen_on(v.get("first_action")),
                     "sample": v.get("sample_url", "")})
        have.add((v["method"], v["path_template"]))
    for k, f in sorted(forms.items(), key=lambda kv: kv[1]["path_template"]):
        if (f["method"], f["path_template"]) in have:
            continue
        have.add((f["method"], f["path_template"]))
        rows.append({"key": k, "method": f["method"], "path": f["path_template"], "params": f["params"],
                     "hidden": f["hidden"], "status": "-", "source": "form-not-submitted", "count": 0,
                     "seen_on": seen_on(None, f.get("state")) + (f"  (submit: {', '.join(f['submit'])})"
                                                                 if f.get("submit") else ""),
                     "sample": f["sample"]})
    for a in d["actions"].values():
        href = a.get("url") or ""
        if a.get("role") != "link" or not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        base = (d["states"].get(a["state"]) or {}).get("url") or m["target"]
        full = href if re.match(r"^https?://", href) else urljoin(base, href)
        sch, host, path, query, frag = url_parts(full)
        if not host_in_scope(host, m["scope"]) or is_static(path):
            continue
        key, tp = api_key("GET", full)
        if ("GET", tp) in have:
            continue
        have.add(("GET", tp))
        rows.append({"key": key, "method": "GET", "path": tp, "params": sorted(
            set(x.split("=", 1)[0] for x in (query or "").split("&") if x)), "hidden": [], "status": "-",
            "source": "ui-link-not-captured", "count": 0,
            "seen_on": f"link: {(a['name'] or '')[:40]} @ {(d['states'].get(a['state']) or {}).get('url', '')}"
                       f" ({a.get('reason') or a['status']})", "sample": full})
    return rows


def write_xlsx(path, headers, rows):
    """Minimal .xlsx writer (standard library only): one sheet, bold header, frozen first row."""
    import zipfile
    from xml.sax.saxutils import escape

    def col(i):
        n, out = i + 1, ""
        while n:
            n, r = divmod(n - 1, 26)
            out = chr(65 + r) + out
        return out

    def cell(ci, ri, v, style=0):
        ref = f"{col(ci)}{ri}"
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return f'<c r="{ref}" s="{style}"><v>{v}</v></c>'
        t = escape(str(v if v is not None else ""))
        t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", t)[:32000]
        return f'<c r="{ref}" t="inlineStr" s="{style}"><is><t xml:space="preserve">{t}</t></is></c>'

    widths = [9, 40, 36, 20, 12, 22, 7, 50, 60]
    sheet_rows = ['<row r="1">' + "".join(cell(i, 1, h, 1) for i, h in enumerate(headers)) + "</row>"]
    for ri, r in enumerate(rows, start=2):
        sheet_rows.append(f'<row r="{ri}">' + "".join(cell(i, ri, v) for i, v in enumerate(r)) + "</row>")
    cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
                   for i, w in enumerate(widths[:len(headers)]))
    last = f"{col(len(headers) - 1)}{max(1, len(rows) + 1)}"
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
             'state="frozen"/></sheetView></sheetViews>'
             f'<cols>{cols}</cols><sheetData>{"".join(sheet_rows)}</sheetData>'
             f'<autoFilter ref="A1:{last}"/></worksheet>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="2"><font><sz val="10"/><name val="Arial"/></font>'
              '<font><b/><sz val="10"/><name val="Arial"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill>'
              '<fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
              '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
              '</styleSheet>')
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>'),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" Target="xl/workbook.xml"/></Relationships>'),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="APIs" sheetId="1" r:id="rId1"/></sheets>'
            '<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">'
            f"APIs!$A$1:${col(len(headers) - 1)}${max(1, len(rows) + 1)}</definedName></definedNames></workbook>"),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'styles" Target="styles.xml"/></Relationships>'),
        "xl/worksheets/sheet1.xml": sheet,
        "xl/styles.xml": styles,
    }
    tmp = path + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    os.replace(tmp, path)


def cmd_report(args):
    S = Store(args.out)
    with S.locked() as S:
        d, m = S.d, S.m
        if m["phase"] == "terminal" and not any(d["actions"][x]["status"] == "deferred_terminal"
                                                for x in d["terminal"]):
            m["phase"] = "done"
        # close leftovers
        for x in list(d["waiting"]):
            a = d["actions"][x]
            if a["status"] in ("waiting", "inactive_unknown"):
                reason = "unmet_precondition" if a["status"] == "waiting" else "inactive_unknown"
                a["status"] = "failed"; a["reason"] = reason
                S.log_issue(x, reason, "unresolved at report time", evidence=a.get("evidence"))
        d["waiting"] = []
        for x, b in d["actions"].items():
            if b["status"] == "running" and b["kind"] != "subgoal":
                b["status"] = "failed"; b["reason"] = "no_verdict"
                S.log_issue(x, "no_verdict", "still running at report time (never closed)")
        failed = [json.loads(l) for l in open(os.path.join(S.out, "failed_flows.jsonl")) if l.strip()]
        by_reason = {}
        for f in failed:
            by_reason[f.get("reason")] = by_reason.get(f.get("reason"), 0) + 1
        st = {}
        for a in d["actions"].values():
            st[a["status"]] = st.get(a["status"], 0) + 1
        real_states = [s for s in d["states"].values() if not s.get("alias_of")]
        apis = sorted(d["apis"].items(), key=lambda kv: (kv[1]["path_template"], kv[1]["method"]))
        by_method = {}
        for k, v in apis:
            by_method[v["method"]] = by_method.get(v["method"], 0) + 1
        inv = build_inventory(d, m)
        link_only = [r for r in inv if r["source"] == "ui-link-not-captured"]
        form_only = [r for r in inv if r["source"] == "form-not-submitted"]
        with open(os.path.join(S.out, "api_list.txt"), "w") as f:
            for r in inv:
                f.write(f"{r['key']}\t{r['status']}\t{r['source']}\tcount={r['count']}\t"
                        f"params={','.join(r['params'])}\n")
        write_xlsx(os.path.join(S.out, "api_list.xlsx"),
                   ["Method", "Path", "Params", "Hidden params", "Status", "Source", "Count", "First seen on",
                    "Sample URL"],
                   [[r["method"], r["path"], ", ".join(r["params"]), ", ".join(r["hidden"]), r["status"],
                     r["source"], r["count"], r["seen_on"], r["sample"]] for r in inv])
        m["link_only"] = len(link_only)
        m["form_only"] = len(form_only)
        server_errors = [(k, v) for k, v in apis if any(isinstance(c, int) and c >= 500 for c in v["statuses"])]
        # hidden_by_role against the reference run
        hbr = []
        if m.get("reference") and os.path.exists(m["reference"]):
            ref = json.load(open(m["reference"]))
            mine = {}
            for s in d["states"].values():
                mine.setdefault(s["url_tpl"], set()).update(s.get("tokens", []))
            controls, views = {}, {}
            for s in ref["states"].values():
                if s.get("alias_of"):
                    continue
                if s["url_tpl"] not in mine:
                    views.setdefault(s["url_tpl"], s["url"])
                    continue
                for t in s.get("tokens", []):
                    if t not in mine[s["url_tpl"]] and "|" in t:
                        controls.setdefault(t, set()).add(s["url_tpl"])
            for ut, u in sorted(views.items()):
                hbr.append({"type": "view_not_reached", "url_tpl": ut, "ref_url": u})
            for t, pages in sorted(controls.items()):
                hbr.append({"type": "control_not_visible", "control": t, "pages": sorted(pages)})
            ref_apis = set(ref.get("apis", {}).keys())
            for k in sorted(ref_apis - set(d["apis"].keys())):
                hbr.append({"type": "api_not_seen", "key": k})
            save_new(os.path.join(S.out, "hidden_by_role.json"), hbr)
        flows = [json.loads(l) for l in open(os.path.join(S.out, "events.jsonl")) if '"flow_' in l]
        L = []
        L.append(f"# Crawl summary — role `{m['role']}` (run {m['run_id']})\n")
        L.append(f"- Target: {m['target']}  | scope: {', '.join(m['scope'])}  | strategy: {m['strategy']}")
        L.append(f"- Phase reached: **{m['phase']}**  | actions executed: {d['counters']['executed']} / {m['limits']['max_actions']}")
        L.append(f"- Screens (states): {len(real_states)}  | template duplicates: {len(d['states']) - len(real_states)}")
        L.append(f"- Endpoints: **{len(apis)}**  (" + ", ".join(f"{k} {v}" for k, v in sorted(by_method.items())) + ")")
        L.append(f"- Links seen but never requested: {m.get('link_only', 0)} (`ui-link-not-captured`)  "
                 f"| forms seen but never submitted: {m.get('form_only', 0)} (`form-not-submitted`)")
        L.append(f"- Inventory total (captured + seen): **{len(inv)}**  — api_list.txt / api_list.xlsx")
        if m.get("logged_out"):
            L.append(f"- Logged-out sweep after the final logout: {m.get('anon_count', 0)} action(s)")
        L.append(f"- Edit/delete mode: `{m['destructive']}`")
        L.append(f"- Static-only endpoints: {sum(1 for _, v in apis if v['source'] == 'static')}")
        L.append(f"- Session lost: {d['counters']['session_lost']}  | relogins: {d['counters']['relogin_ok']}")
        L.append(f"- Resources created: {json.dumps(d['resources'])}")
        owned = d.get("owned", [])
        live = [o for o in owned if not o.get("deleted")]
        g = d.get("guard", {})
        blocked_n = sum(1 for v in d["apis"].values() if v.get("guard_blocked"))
        if server_errors:
            L.append("\n## Server errors (5xx)\n")
            L.append("Inputs that made the server fail. Worth a look in the security test phase.\n")
            for k, v in server_errors:
                L.append(f"- `{k}` -> {','.join(map(str, v['statuses']))}  e.g. {v['sample_url']}")
        L.append("\n## Ownership (issue 3)\n")
        if m["destructive"] == "free":
            L.append("- Not enforced: `DESTRUCTIVE=free` (lab coverage mode, any record may be edited/deleted).")
            L.append(f"- Records this run created that the ledger could identify by id: {len(owned)}")
        else:
            L.append(f"- Write guard: **{g.get('status', 'off')}**  | data created by this run: {len(owned)} "
                     f"(deleted again: {len(owned) - len(live)}, left: {len(live)})")
            L.append(f"- Endpoints whose write was blocked (recorded, not executed): {blocked_n}")
            L.append(f"- Ownership violations: **{m.get('violations', 0)}**" +
                     ("  ← a write reached data this run did not create; see failed_flows.jsonl" if m.get("violations") else ""))
            if live:
                L.append("- Left over (created, not deleted): " + ", ".join(f"{o['noun']}#{o['id']}" for o in live[:30]))
        L.append("\n## Action status\n")
        for k, v in sorted(st.items()):
            L.append(f"- {k}: {v}")
        reasons = {}
        for a in d["actions"].values():
            if a["status"] in ("skipped", "failed") and a.get("reason"):
                reasons[a["reason"]] = reasons.get(a["reason"], 0) + 1
        if reasons:
            L.append("\n## Not executed, by reason\n")
            for k, v in sorted(reasons.items()):
                L.append(f"- {k}: {v}")
        if st.get("running"):
            L.append(f"\n> WARNING: {st['running']} action(s) were handed out but never finished "
                     "(no harvest/fail/retry). Check events.jsonl.")
        L.append("\n## Flows\n")
        for e in flows:
            L.append(f"- {e['ts']} {e['event']} {e.get('flow')}")
        if m.get("reference"):
            L.append(f"\n## Compared with reference run\n\n- Differences recorded: {len(hbr)} (see hidden_by_role.json)")
        with open(os.path.join(S.out, "summary.md"), "w") as f:
            f.write("\n".join(L) + "\n")
        F = [f"# Failed / blocked / skipped flows — role `{m['role']}`\n"]
        for cat in ("violation", "failed", "blocked", "skipped", "finding"):
            rows = [f for f in failed if f.get("category") == cat]
            F.append(f"\n## {cat} ({len(rows)})\n")
            reasons = {}
            for r in rows:
                reasons.setdefault(r.get("reason"), []).append(r)
            for rs, items in sorted(reasons.items()):
                F.append(f"### {rs} — {len(items)}")
                for it in items[:40]:
                    F.append(f"- `{it.get('label', '')}` @ {it.get('url', '')} — {it.get('detail', '')}"
                             + (f" — needs: {','.join(it['needs'])}" if it.get("needs") else "")
                             + (f" — path: {' > '.join(it.get('click_path') or [])}" if it.get("click_path") else ""))
                if len(items) > 40:
                    F.append(f"- … {len(items) - 40} more in failed_flows.jsonl")
        static_hint = [f for f in failed if f.get("reason") in ("inactive_unknown", "unmet_precondition")]
        if static_hint:
            F.append("\n## Next step\n\nSome controls never became usable. Static discovery: if the target "
                     "publishes an OpenAPI/Swagger document, write one `METHOD /path` line per operation to a "
                     "file and import it with `crawlstate.py static --file <file>`.")
        with open(os.path.join(S.out, "failed_summary.md"), "w") as f:
            f.write("\n".join(F) + "\n")
        print(f"OK report: summary.md, failed_summary.md, api_list.txt, api_list.xlsx"
              + (", hidden_by_role.json" if m.get("reference") else "")
              + f" | endpoints={len(apis)} failed_rows={len(failed)} phase={m['phase']}")


def norm_route(path):
    """Comparable route: no host/query, every parameter or id segment -> {id}, no trailing slash."""
    path = re.sub(r"^https?://[^/]+", "", path.strip()).split("?", 1)[0].split("#", 1)[0]
    out = []
    for seg in [x for x in path.split("/") if x]:
        if re.fullmatch(r"<[^>]+>|\{[^}]+\}|:[A-Za-z_]\w*|\[[^\]]+\]", seg) or is_id(seg):
            out.append("{id}")
        else:
            out.append(seg.lower())
    return "/" + "/".join(out)


def cmd_score(args):
    """Compare the inventory with a ground-truth route list (one 'METHOD /path' per line)."""
    truth = []
    for line in open(args.truth, encoding="utf-8", errors="replace"):
        t = line.strip()
        if not t or t.startswith("#"):
            continue
        parts = re.split(r"[\s,;]+", t)
        if len(parts) < 2 or parts[0].upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            continue
        truth.append((parts[0].upper(), norm_route(parts[1]), parts[1]))
    S = Store(args.out)
    with S.locked(write=False) as S0:
        inv = build_inventory(S0.d, S0.m)
        m = S0.m
    found = {}
    for r in inv:
        k = (r["method"], norm_route(r["path"]))
        prev = found.get(k)
        if not prev or (prev != "runtime" and r["source"] == "runtime"):
            found[k] = r["source"]
    tset = {(mth, rt) for mth, rt, _ in truth}
    rows, captured, seen = [], 0, 0
    for mth, rt, orig in truth:
        src = found.get((mth, rt))
        if src == "runtime":
            captured += 1; mark = "CAPTURED"
        elif src:
            seen += 1; mark = f"SEEN ({src})"
        else:
            mark = "MISSING"
        rows.append((mark, mth, orig))
    extra = sorted(k for k in found if k not in tset and found[k] == "runtime")
    n = max(1, len(truth))
    L = [f"# Coverage — role `{m['role']}` (run {m['run_id']}) vs {os.path.basename(args.truth)}\n",
         f"- Ground truth endpoints: **{len(truth)}**",
         f"- Captured (request really sent): **{captured}** ({100 * captured / n:.0f}%)",
         f"- Seen only (link/form found, never sent): {seen}",
         f"- Captured + seen: {captured + seen} ({100 * (captured + seen) / n:.0f}%)",
         f"- Missing: {len(truth) - captured - seen}",
         f"- Captured but not in the truth list: {len(extra)}\n",
         "| Result | Method | Path |", "|---|---|---|"]
    L += [f"| {a} | {b} | `{c}` |" for a, b, c in sorted(rows, key=lambda x: (x[0] != "MISSING", x[0], x[2]))]
    if extra:
        L.append("\n## Not in the truth list\n")
        L += [f"- {a} `{b}`" for a, b in extra]
    with open(os.path.join(args.out, "score.md"), "w") as f:
        f.write("\n".join(L) + "\n")
    print("\n".join(L[1:7]))
    for a, b, c in rows:
        if a != "CAPTURED":
            print(f"  {a:30} {b:6} {c}")
    print(f"OK score.md written")


# --------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(prog="crawlstate.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default=os.environ.get("CRAWL_OUT", "./out"),
                   help="output dir of this role run (or env CRAWL_OUT)")
    sp = p.add_subparsers(dest="cmd", required=True)

    s = sp.add_parser("score", help="coverage against a ground-truth list of 'METHOD /path' lines")
    s.add_argument("--truth", required=True); s.set_defaults(fn=cmd_score)

    s = sp.add_parser("managed", help="ARTEX managed crawl preflight (proxy identity, write policy)")
    s.set_defaults(fn=cmd_managed)

    s = sp.add_parser("pw", help="run playwright-cli with the right browser (and managed proxy): "
                                 "pw [--session SES] -- <args>")
    s.add_argument("--session", help="browser session (ignored in a managed crawl: ARTEX_CRAWL_SESSION wins)")
    s.add_argument("argv", nargs=argparse.REMAINDER); s.set_defaults(fn=cmd_pw)

    s = sp.add_parser("init", help="create a new run")
    s.add_argument("--role", required=True); s.add_argument("--rank", type=int, default=0)
    s.add_argument("--target", required=True); s.add_argument("--scope", required=True)
    s.add_argument("--strategy", default="bfs_dfs", choices=["bfs_dfs", "bfs", "dfs", "best_first"])
    s.add_argument("--destructive", default="late", choices=["late", "skip", "inline", "free"])
    s.add_argument("--allow-password-change", action="store_true")
    s.add_argument("--no-anon-sweep", action="store_true",
                   help="do not crawl the logged-out pages (sign-up, login page) after the final logout")
    s.add_argument("--anon-actions", type=int, default=25, help="action budget of the anonymous sweep")
    s.add_argument("--session"); s.add_argument("--run-id"); s.add_argument("--reference")
    s.add_argument("--auth-marker", default=None)
    s.add_argument("--login-url-re", default=r"/(login|signin|sign-in|dang-nhap)\b")
    s.add_argument("--settle", type=float, default=1.0)
    s.add_argument("--max-depth", type=int, default=8); s.add_argument("--max-actions", type=int, default=600)
    s.add_argument("--max-states", type=int, default=250); s.add_argument("--stale-k", type=int, default=6)
    s.add_argument("--max-retries", type=int, default=2); s.add_argument("--max-subgoal-depth", type=int, default=3)
    s.add_argument("--max-final-passes", type=int, default=2); s.add_argument("--sibling-keep", type=int, default=1)
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)

    s = sp.add_parser("observe", help="register the current screen (or --check a state)")
    s.add_argument("--url", required=True); s.add_argument("--snapshot", required=True)
    s.add_argument("--from", dest="from_action"); s.add_argument("--title"); s.add_argument("--check")
    s.set_defaults(fn=cmd_observe)

    s = sp.add_parser("hidden", help="register hidden/disabled controls from a DOM scan file")
    s.add_argument("--state", required=True); s.add_argument("--file", required=True)
    s.set_defaults(fn=cmd_hidden)

    s = sp.add_parser("next", help="get the next action (BFS/DFS + phases)")
    s.add_argument("--at"); s.set_defaults(fn=cmd_next)

    s = sp.add_parser("locate", help="find the current ref of an action in a snapshot")
    s.add_argument("--action", required=True); s.add_argument("--snapshot", required=True)
    s.set_defaults(fn=cmd_locate)

    s = sp.add_parser("inputs", help="list form fields of a snapshot")
    s.add_argument("--snapshot", required=True); s.set_defaults(fn=cmd_inputs)

    s = sp.add_parser("api", help="record a saved `requests` output")
    s.add_argument("--file", required=True); s.add_argument("--action"); s.set_defaults(fn=cmd_api)

    s = sp.add_parser("harvest", help="after an action: capture APIs, snapshot, register screen")
    s.add_argument("--action"); s.add_argument("--settle", type=float)
    s.add_argument("--no-dom-scan", action="store_true"); s.set_defaults(fn=cmd_harvest)

    s = sp.add_parser("restore", help="bring the browser back to a state")
    s.add_argument("--to", required=True)
    s.add_argument("--action", help="the action you are about to run (enables element-based match)")
    s.set_defaults(fn=cmd_restore)

    s = sp.add_parser("relogin", help="restore the session from auth.json")
    s.set_defaults(fn=cmd_relogin)

    s = sp.add_parser("step", help="loop steps 1-3 in one call: next, relogin/restore/direct, fresh locate")
    s.set_defaults(fn=cmd_step)

    s = sp.add_parser("auto", help="autopilot plain clicks/links until something needs judgment (HANDOFF)")
    s.add_argument("--max", type=int, default=25)
    s.set_defaults(fn=cmd_auto)

    s = sp.add_parser("overlay", help="close a modal overlay that blocks the page (its own close button)")
    s.set_defaults(fn=cmd_overlay)

    s = sp.add_parser("authcheck"); s.add_argument("--snapshot", required=True); s.add_argument("--url", required=True)
    s.set_defaults(fn=cmd_authcheck)

    s = sp.add_parser("need", help="action blocked by missing data")
    s.add_argument("action"); s.add_argument("--needs", required=True); s.add_argument("--evidence")
    s.set_defaults(fn=cmd_need)

    s = sp.add_parser("produce", help="data was created"); s.add_argument("--resource", required=True)
    s.add_argument("--by"); s.add_argument("--count", type=int, default=1); s.set_defaults(fn=cmd_produce)

    s = sp.add_parser("consume", help="data was used up"); s.add_argument("--resource", required=True)
    s.add_argument("--count", type=int, default=1); s.set_defaults(fn=cmd_consume)

    s = sp.add_parser("retry", help="retry an action now (or fail it after max retries)")
    s.add_argument("action"); s.add_argument("--reason", required=True); s.add_argument("--detail")
    s.add_argument("--screenshot"); s.set_defaults(fn=cmd_retry)

    s = sp.add_parser("defer", help="inactive_unknown: retry in the final pass")
    s.add_argument("action"); s.add_argument("--evidence"); s.add_argument("--detail")
    s.set_defaults(fn=cmd_defer)

    s = sp.add_parser("mark", help="set status (done | hidden_by_role)")
    s.add_argument("action"); s.add_argument("--status", required=True, choices=["done", "hidden_by_role"])
    s.add_argument("--detail"); s.add_argument("--evidence"); s.set_defaults(fn=cmd_mark)

    s = sp.add_parser("fail", help="log a failed/blocked/skipped action")
    s.add_argument("action"); s.add_argument("--reason", required=True); s.add_argument("--detail")
    s.add_argument("--screenshot"); s.add_argument("--request"); s.add_argument("--evidence")
    s.set_defaults(fn=cmd_fail)

    s = sp.add_parser("session"); s.add_argument("--event", required=True, choices=["lost", "restored", "relogin_failed"])
    s.add_argument("--action"); s.set_defaults(fn=cmd_session)

    s = sp.add_parser("guard", help="browser write guard: on (install + self-test) | off | status")
    s.add_argument("op", choices=["on", "off", "status"]); s.set_defaults(fn=cmd_guard)

    s = sp.add_parser("owncheck", help="is the target of an edit/delete control data we created?")
    s.add_argument("--action", required=True); s.add_argument("--pick", action="store_true",
                                                                help="check all same-name controls, return an OWNED one")
    s.set_defaults(fn=cmd_owncheck)

    s = sp.add_parser("owned", help="list data created by this run"); s.add_argument("--last", type=int, default=30)
    s.set_defaults(fn=cmd_owned)

    s = sp.add_parser("modify", help="this action edits an existing record: run it in the late phase")
    s.add_argument("action"); s.set_defaults(fn=cmd_modify)

    s = sp.add_parser("terminal", help="move an action to the terminal queue (session-ending)")
    s.add_argument("action"); s.add_argument("--detail"); s.set_defaults(fn=cmd_terminal)

    s = sp.add_parser("flow"); s.add_argument("op", choices=["start", "end"]); s.add_argument("--name", default="flow")
    s.add_argument("--action"); s.set_defaults(fn=cmd_flow)

    s = sp.add_parser("static", help="import a static endpoint list (METHOD /path per line)")
    s.add_argument("--file", required=True); s.set_defaults(fn=cmd_static)

    s = sp.add_parser("status"); s.set_defaults(fn=cmd_status)
    s = sp.add_parser("report"); s.set_defaults(fn=cmd_report)

    args = p.parse_args()
    global UPLOAD_DIR
    UPLOAD_DIR = os.path.join(os.path.abspath(args.out), "tmp")
    args.fn(args)


if __name__ == "__main__":
    main()
