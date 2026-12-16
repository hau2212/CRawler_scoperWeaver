#!/usr/bin/env python3
"""crawlstate.py - state ledger and crawl engine of the api-recon skill (v3).

v3 inverts control: `run` is a deterministic engine that executes every click,
link, form, search, select and toggle itself (no model turn per action), chooses
the next action by score (novelty, learned gain per kind, distance to the API
targets found in the client-side JavaScript, plus a share of random picks) and
hands only what it cannot do to the agent (`help`). The ledger keeps the books
so nothing is forgotten:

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
import random
import re
import subprocess
import sys
import time
from contextlib import contextmanager, redirect_stdout
import io
from datetime import datetime, timezone
from urllib.parse import urlsplit, urljoin, unquote_plus

VERSION = "3.1.4"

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
# closing/leaving controls are never form submits ("Close search", "Cancel", "Back")
CLOSE_RE = re.compile(r"^\s*(close|cancel|back|dismiss|hide|đóng|hủy|huỷ|quay lại)\b", re.I)
# whole-application wipes (a lab's "RESET DB" button, reseed demo data): never run, they destroy the data
# of every role and of the run itself (v3.1.2)
SYSTEM_KILL_RE = re.compile(
    r"\b(reset|wipe|reseed|re-seed|seed|purge|truncate|drop|factory[- ]?reset|reinitiali[sz]e)\b[\w\s/&-]{0,24}?"
    r"\b(db|dbs|database|databases|all data|everything|system|application|app data|demo data|sample data|lab)\b"
    r"|\b(reset|wipe|reseed|seed)[\s_-]?(db|database)\b|\b(db|database)[\s_-]?(reset|wipe|reseed|seed)\b"
    r"|x(?:óa|oá|oa) (toàn bộ|tất cả) dữ liệu|khôi phục dữ liệu (gốc|mặc định)|đặt lại (cơ sở )?dữ liệu"
    # v3.1.4: "Reset data", "Clear all data", Japanese/Chinese "initialize" (初期化 / 初始化 / 重置数据)
    r"|\breset\s+(all\s+)?(the\s+)?data\b|\b(wipe|erase|clear)\s+(all|every)\s+(the\s+)?data\b"
    r"|初期化|データ(を)?(リセット|消去|削除)|初始化|重置数据|khởi tạo lại dữ liệu", re.I)
SYSTEM_PATH_RE = re.compile(r"(^|/)(system[/_-])?(reset|wipe|reseed|seed|purge|truncate|factory[-_]?reset|"
                            r"reset[-_]?(db|database|data)|(db|database)[-_]?(reset|wipe|seed)|reinit)"
                            r"(\.\w{1,5})?(/|$|\?)", re.I)
# a page or link whose address IS the wipe (/resetData.php, /admin/reset-db, #/system/reset): every
# button there runs it. Stricter than SYSTEM_PATH_RE: /password/reset is not one (v3.1.4)
SYSTEM_PAGE_RE = re.compile(r"(^|/)(system[/_-]?(reset|wipe|reseed|reinit|init)|factory[-_]?reset|"
                            r"(reset|wipe|reseed|seed|purge|truncate|clear|reinit|init(iali[sz]e)?)[-_]?"
                            r"(db|database|data|all[-_]?data|demo[-_]?data|lab)|"
                            r"(db|database|data)[-_]?(reset|wipe|reseed|seed|purge|init|reinit))"
                            r"(\.\w{1,5})?(/|$|\?)", re.I)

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
# extension, framework bundles. Kept in the inventory as `runtime-asset` (v3.1.4).
STATIC_DIR_RE = re.compile(
    r"^/(assets|static|_next/static|build|dist|fonts|images|img|media|i18n|locales|webjars)/", re.I)
# Realtime transport handshakes/polling (socket.io, SockJS, dev-server HMR): kept as APIs (v3.1.4).
TRANSPORT_RE = re.compile(r"^/(socket\.io|sockjs(-node)?|__webpack_hmr|_next/webpack-hmr)(/|$)", re.I)


def is_static(path, method="GET"):
    """A front-end asset (script, style, image, font fetched with GET). v3.1.4: assets stay in the
    inventory (flagged `runtime-asset`); this only keeps them out of the crawl's own learning and of
    the API targets read from the client code. A write is never an asset whatever its path ends with
    (DELETE /api/attachments/photo.png), and realtime transport (socket.io) is an API like any other."""
    if (method or "GET").upper() not in ("GET", "HEAD"):
        return False
    return bool(STATIC_EXT_RE.search(path) or STATIC_DIR_RE.match(path))

REASONS = {
    # category: failed
    "validation_failed": "failed", "restore_failed": "failed",
    "element_not_found": "failed", "session_lost": "failed",
    "server_error": "failed", "timeout": "failed",
    "unmet_precondition": "failed", "inactive_unknown": "failed",
    "dependency_cycle": "failed", "unexpected_navigation": "failed",
    "no_verdict": "failed", "no_request": "failed", "anon_login_skipped": "skipped",
    "needs_agent": "failed", "goal_not_reached": "failed", "login_form_skipped": "skipped",
    # category: blocked
    "blocked_captcha": "blocked", "blocked_mfa": "blocked", "blocked_system": "skipped",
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
# a record named by its uploaded file (attachments, photos, documents): /attachments/report.pdf (v3.1.4)
FILE_SEG_RE = re.compile(r"^[^/.][^/]*\.(png|jpe?g|gif|webp|bmp|svg|ico|tiff?|heic|avif|pdf|docx?|xlsx?|pptx?|"
                         r"odt|ods|rtf|zip|rar|7z|gz|tgz|mp3|mp4|m4a|wav|webm|mov|avi)$", re.I)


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
    if FILE_SEG_RE.match(seg):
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
REVEAL_ROLES = {"button", "link", "menuitem"}
BOX_RE = re.compile(r"box[=:]\s*\[?\s*(-?[\d.]+)[,\s]+(-?[\d.]+)[,\s]+(-?[\d.]+)[,\s]+(-?[\d.]+)")


def parse_snapshot(text, hints=None):
    """Elements of a playwright-cli snapshot. `hints` (ref -> label, from the `.hints.json` sidecar
    that take_snapshot writes) names the controls the snapshot shows without a name (icon buttons):
    see read_snapshot / annotate_unnamed."""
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
        ancestors = [r for _, r, _, _ in stack]
        refm = REF_RE.search(rest)
        clickable = "cursor=pointer" in rest
        boxm = BOX_RE.search(rest)
        box = [float(x) for x in boxm.groups()] if boxm else None
        # v3.1.4: a named control drawn with a zero-size box and no ref inside a visible row: it is
        # shown only on hover (row actions: "Remove Member", a trash icon on a card) -> keep it with
        # the row's ref so the engine can hover the row (or click it from the DOM)
        reveal = None
        if not refm and name.strip() and role in REVEAL_ROLES and "[disabled" not in rest \
                and box is not None and (box[2] <= 1 or box[3] <= 1):
            for _, _, r_, b_ in reversed(stack):
                if b_ is not None and (b_[2] <= 1 or b_[3] <= 1):
                    break                  # the container itself is not drawn: a hidden view, not a row
                if r_ and b_:
                    reveal = r_
                    break
        # newer playwright-cli prints disabled controls WITHOUT a ref: keep them (ref None) so a
        # disabled submit button is known before its form is filled
        if (refm or reveal or ("[disabled" in rest and role in INTERACTIVE_ROLES)) \
                and (role in INTERACTIVE_ROLES or clickable):
            valm = re.search(r"\]\s*:\s*(.+)$", rest)
            el = {
                "value": (valm.group(1).strip().strip('"').strip("'") if valm else ""),
                "role": role if role in INTERACTIVE_ROLES else "clickable",
                "name": name, "ref": refm.group(1) if refm else None, "order": order,
                "disabled": "[disabled" in rest,
                "expanded": "[expanded" in rest,
                "checked": "[checked" in rest,
                "region": "chrome" if any(a in CHROME_ROLES for a in ancestors) else
                          ("dialog" if any(a in ("dialog", "alertdialog") for a in ancestors) else "main"),
                "box": box,
                "_indent": indent,
            }
            if reveal:
                el["reveal"] = reveal
            order += 1
            elements.append(el)
            if role == "link":
                last_link = el
        stack.append((indent, role, refm.group(1) if refm else None, box))
    annotate_unnamed(elements, hints)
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


# --------------------------------------------------------------------------
# Unnamed controls (icon buttons). The accessibility snapshot names a control from its text,
# aria-label, title or alt only, so an icon button (trash, pencil, paper plane, "x", a material
# ligature hidden from assistive tech) has NO name. Every such button used to get the same
# token `button|` -> edit / delete / send buttons of a page merged into one action, and a delete
# icon that appeared after an upload was "already known". v3.1: right after each snapshot one
# eval reads the DOM evidence of every unnamed control (matched by its box: the snapshot boxes
# are the viewport rectangles) and derives its function -> a stable synthetic name such as
# "delete attachment [icon]" that the rest of the ledger (token, kind, siblings, locate) uses.
# --------------------------------------------------------------------------
ANNOTATE_ROLES = {"button", "link", "menuitem", "tab", "treeitem", "clickable"}
HAS_WORD_RE = re.compile(r"[^\W_]", re.U)
SYMBOL_VERBS = {
    "×": "close", "✕": "close", "✖": "close", "⨯": "close", "╳": "close", "✗": "close", "✘": "close",
    "+": "add", "＋": "add", "➕": "add", "−": "decrease", "–": "decrease", "-": "decrease", "➖": "decrease",
    "✎": "edit", "✏": "edit", "🖉": "edit", "🖊": "edit", "📝": "edit", "🗑": "delete", "🗙": "close",
    "⋮": "more", "⋯": "more", "…": "more", "⁝": "more", "☰": "menu", "≡": "menu", "✓": "save", "✔": "save",
    "🔍": "search", "🔎": "search", "↻": "refresh", "⟳": "refresh", "🔄": "refresh", "⚙": "settings",
    "★": "favorite", "☆": "favorite", "♥": "favorite", "❤": "favorite", "♡": "favorite", "👁": "view",
    "📎": "upload", "⬇": "download", "⤓": "download", "📋": "copy", "🔗": "share", "✉": "send", "➤": "send",
    "➜": "next", "→": "next", "←": "previous",
}
# word -> function (icon names, handler names, test ids, tooltips; joined pairs cover "paper-plane")
HINT_VERBS = {
    "delete": ("delete", "del", "remove", "rm", "trash", "trashcan", "bin", "garbage", "destroy", "erase",
               "discard", "unlink", "deletion", "xoa"),
    "clear": ("clear", "eraser"),
    "edit": ("edit", "pen", "pencil", "modify", "rename", "editing", "penalt", "pentosquare", "sua"),
    "send": ("send", "plane", "paperplane", "submit", "post", "publish", "gui"),
    "save": ("save", "floppy", "disk", "check", "tick", "done", "confirm", "ok", "apply", "luu"),
    "upload": ("upload", "attach", "paperclip", "clip", "import", "cloudupload"),
    "download": ("download", "export", "clouddownload"),
    "log out": ("logout", "logoff", "signout", "poweroff", "rightfrombracket", "arrowrightfrombracket"),
    "add": ("add", "plus", "create", "new", "insert", "append", "them"),
    "decrease": ("minus", "decrement", "decrease", "subtract", "dec"),
    "increase": ("increment", "increase", "inc"),
    "copy": ("copy", "clone", "duplicate", "clipboard"),
    "share": ("share",),
    "favorite": ("star", "heart", "like", "favorite", "favourite", "bookmark", "wishlist"),
    "refresh": ("refresh", "sync", "reload", "rotate", "redo", "repeat", "retry", "arrowsrotate"),
    "settings": ("cog", "gear", "settings", "setting", "sliders", "wrench", "preferences", "config", "configure"),
    "search": ("search", "magnifying", "magnifier", "magnifyingglass", "find", "lookup"),
    "filter": ("filter", "funnel"),
    "sort": ("sort", "sorting"),
    "next": ("next", "forward", "arrowright", "chevronright", "angleright", "caretright", "navigatenext"),
    "previous": ("previous", "prev", "backward", "arrowleft", "chevronleft", "angleleft", "caretleft",
                 "navigatebefore"),
    "reply": ("reply",),
    "comment": ("comment", "comments", "chat", "speech"),
    "more": ("ellipsis", "dots", "more", "kebab", "overflow", "options", "meatball", "morevert", "morehoriz"),
    "menu": ("bars", "hamburger", "menu", "navicon", "burger"),
    "expand": ("chevron", "caret", "angle", "expand", "collapse", "toggle", "unfold", "expandmore",
               "expandless"),
    "view": ("eye", "view", "show", "preview", "details", "detail", "info", "open", "visibility", "visible"),
    "print": ("print",),
    "close": ("close", "times", "xmark", "x", "cancel", "dismiss", "clearx"),
}
HINT_ORDER = list(HINT_VERBS)          # precedence when one string names several functions
HINT_WORD = {}
for _v, _ws in HINT_VERBS.items():
    for _w in _ws:
        HINT_WORD.setdefault(_w, _v)
HINT_WEIGHT = {"onclick": 3, "href": 3, "action": 3, "testid": 3, "tip": 3, "title": 3,
               "lig": 2.5, "icon": 2.5, "sym": 2.5, "id": 2, "name": 2, "cls": 2, "value": 2,
               "danger": 1, "input": 1, "submit": 1}
NOUN_SOURCES = ("onclick", "href", "action", "testid", "tip", "title", "id", "name", "cls", "value", "input")
JS_WORDS = {"function", "return", "if", "else", "var", "let", "const", "this", "event", "window", "document",
            "true", "false", "null", "undefined", "prevent", "default", "stop", "propagation", "confirm",
            "alert", "prompt", "handle", "handler", "on", "do", "async", "await", "self", "app", "vm"}
HINT_GENERIC = set((
    "btn button buttons icon icons fa fas far fal fab fad fass fa-solid solid regular light thin duotone sharp "
    "bi mdi material symbols outlined round rounded lucide feather heroicon heroicons ion ionicon svg sm lg xs md "
    "xl xxl primary secondary tertiary outline link text ghost flat raised stroked mat mdc mini ng small large ml "
    "mr mt mb mx my px py pl pr pt pb me ms gap shadow border hover focus active disabled item items row rows col "
    "cell action actions control controls ctrl el js the an of to for and this event id onclick click handle "
    "handler function return false true null undefined window document ripple focusable aria hidden data testid "
    "alt trigger var let const if app state current list box wrapper container wrap card section div span li ul "
    "tr td th table group panel content body inner outer main form fieldset field input area block inline flex "
    "grid float right left top bottom end start center pull cursor pointer clickable touch target layer indicator "
    "label wide full width height square circle png jpg jpeg gif webp img image images assets static sprite use "
    "href xlink symbol hash em ui ux ant mui chakra mantine base root tooltip title tip describedby cdk persistent "
    "textarea write enter type your here please message new add edit delete remove value name element elements "
    "dark white black red green blue gray grey danger success warning info muted btns tool toolbar tools inline "
    "selected mdc-button mat-mdc unbounded").split())


def is_unnamed(el):
    """A control the snapshot shows without a usable name: no letter or digit in it (icon only,
    or a symbol such as '×' '+' '⋮'). Pagination arrows keep their own handling."""
    if el.get("role") not in ANNOTATE_ROLES:
        return False
    nm = (el.get("name") or "").strip()
    if HAS_WORD_RE.search(nm):
        return False
    return not (nm and PAGINATION_RE.search(nm))


def ev_words(text, code=False):
    s = str(text or "")
    if code:                                   # handler code: drop string literals (ids, messages)
        s = re.sub(r"(['\"`])(?:\\.|(?!\1).)*\1", " ", s)
    s = re.sub(r"\b\w*\d\w*\b", " ", s)            # tokens carrying digits are ids, not words
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    return [w for w in re.split(r"[^a-z]+", s.lower()) if w]


def hint_verbs(words):
    ws = list(words)
    joined = ws + [ws[i] + ws[i + 1] for i in range(len(ws) - 1)] + \
        [ws[i] + ws[i + 1] + ws[i + 2] for i in range(len(ws) - 2)]
    return {HINT_WORD[w] for w in joined if w in HINT_WORD}


NOUN_STOP = set("delete del remove edit add send save submit post update create new open close show view toggle "
                "click confirm cancel clear upload download copy insert append modify rename publish apply "
                "trash pen pencil plus minus times xmark eye check tick done".split())


def hint_nouns(words, limit=2, verb=""):
    out = []
    for w in words:
        if len(w) < 3 or w in HINT_GENERIC or w in NOUN_STOP or w in JS_WORDS or w in out:
            continue
        if verb and HINT_WORD.get(w) == verb:
            continue
        out.append(w)
        if len(out) >= limit:
            break
    return out


ROWISH_RE = re.compile(r"(^|[^a-z])(li|tr|row|listitem|gridcell|item|chip|tag|token|badge|pill|attachment|file|"
                       r"entry|card|upload)", re.I)


BAR_CTX_RE = re.compile(r"(toolbar|navbar|nav-?bar|app-?bar|top-?bar|header|search|menu|dialog|modal|snack|toast|"
                        r"alert|banner|notification)", re.I)


def derive_label(el, js_ev=None, ctx="", slot=-1):
    """Synthetic name of an unnamed control from its evidence -> (label, function) or (None, '')
    when the control must stay as it is (a clickable tile with text of its own)."""
    nm = (el.get("aname") if el.get("synthetic") else el.get("name")) or ""
    nm = nm.strip()
    ev = list(js_ev or [])
    if el.get("value"):
        ev.append(["lig", el["value"]])
    sym = nm if nm else ""
    for ch in sym:
        if ch in SYMBOL_VERBS:
            ev.append(["sym", SYMBOL_VERBS[ch]])
            break
    if el.get("role") == "clickable":
        own = " ".join(t for s, t in ev if s == "lig")
        if HAS_WORD_RE.search(own) and not hint_verbs(ev_words(own)):
            return None, ""                # a tile/card that carries its own text: unchanged
        if not js_ev and not any(s in ("sym", "lig") for s, _ in ev):
            return None, ""
    best = None
    for i, (src, text) in enumerate(ev):
        code = src in ("onclick", "href", "action")
        ws = ev_words(text, code)
        if src in ("tip", "title") and len(ws) > 6:
            continue                    # a sentence (a description, a hint) is not a control label
        if src == "lig" and len(ws) > 3:
            continue
        if code:
            ws = [w for w in ws if w not in JS_WORDS]
        if src == "danger":
            verbs = {"delete"}
        elif src in ("input", "submit"):
            verbs = {"send"}
        else:
            if src not in ("icon", "lig", "sym", "cls", "title"):
                ws = [w for w in ws if w != "x"]          # a lone "x" means close only as an icon
            verbs = hint_verbs(ws)
        if not verbs:
            continue
        v = min(verbs, key=HINT_ORDER.index)
        cand = (HINT_WEIGHT.get(src, 1), -HINT_ORDER.index(v), -i)
        if best is None or cand > best[0]:
            best = (cand, v, src, ws)
    verb = best[1] if best else ""
    noun = []
    if best and best[2] in NOUN_SOURCES:
        noun = hint_nouns(best[3], limit=1 if best[2] == "input" else 2, verb=verb)
    if not noun:
        for src, text in ev:
            if src in ("testid", "id", "name", "onclick", "action") and not hint_verbs(ev_words(text)):
                noun = hint_nouns(ev_words(text), verb=verb)
                if noun:
                    break
    if not noun and ctx:
        noun = hint_nouns(ev_words(ctx), limit=1, verb=verb)
    if verb == "close" and el.get("region") not in ("dialog", "chrome") and ctx and ROWISH_RE.search(ctx) \
            and not BAR_CTX_RE.search(ctx):
        verb = "remove"                    # an "x" on a list row / chip / file removes it
    mark = f"[{nm}]" if nm else "[icon]"
    if verb:
        return " ".join([verb] + noun[:2]) + " " + mark, verb
    slot_s = f" ({chr(97 + slot)})" if 0 <= slot < 26 else ""
    ckey = ""
    if ctx:                                  # the row's own class (or tag) keeps two kinds of rows apart
        tail = ctx.split(".", 1)[1] if "." in ctx else ctx.split("#")[0]
        ckey = next((w for w in ev_words(tail) if w not in ("div", "span")), "")
    return f"icon {' '.join(noun[:1]) or ckey or el.get('role', 'control')}{slot_s} {mark}".replace("  ", " "), ""


def annotate_unnamed(elements, hints):
    """Give every unnamed control its synthetic name (sidecar hints when present, else what the
    snapshot itself shows: an icon ligature or a symbol)."""
    for e in elements:
        if not is_unnamed(e):
            continue
        h = (hints or {}).get(e["ref"]) if e.get("ref") else None
        if h is not None:
            label, verb = h.get("label"), h.get("verb", "")
        else:
            label, verb = derive_label(e)
            if e["role"] in ("clickable",) and not verb:
                label = None
        if not label:
            continue
        e["aname"], e["name"], e["hint"], e["synthetic"] = e["name"], label, verb, True


HINT_JS = r"""(() => {
const T = __TARGETS__;
const INTER = 'button,a[href],input,select,textarea,summary,[role],[onclick],[tabindex]';
const all = Array.from(document.querySelectorAll('body *'));
const cache = new Map();
const R = e => { let r = cache.get(e); if (!r) { const b = e.getBoundingClientRect(); r = [b.left, b.top, b.width, b.height]; cache.set(e, r); } return r; };
const isI = e => { try { return e.matches(INTER) || getComputedStyle(e).cursor === 'pointer'; } catch (x) { return false; } };
const used = new Set();
const near = (r, b) => Math.abs(r[0] - b[0]) <= 2 && Math.abs(r[1] - b[1]) <= 2 && Math.abs(r[2] - b[2]) <= 2 && Math.abs(r[3] - b[3]) <= 2;
const byBox = b => { let best = null, bi = false;
  for (const e of all) { if (used.has(e)) continue; const r = R(e); if (!r[2] && !r[3]) continue; if (!near(r, b)) continue;
    const ei = isI(e); if (!best || (ei && !bi)) { best = e; bi = ei; } }
  return best; };
const plain = e => { if ((e.getAttribute('aria-label') || e.getAttribute('title') || '').trim()) return false;
  const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT); let s = '', n;
  while ((n = w.nextNode())) { let hid = false; for (let p = n.parentElement; p && p !== e.parentElement; p = p.parentElement) { if (p.getAttribute && p.getAttribute('aria-hidden') === 'true') { hid = true; break; } } if (!hid) s += n.textContent; }
  return !/[\p{L}\p{N}]/u.test(s); };
let pool = null;
const byOrder = () => { if (!pool) pool = all.filter(e => e.matches('button,[role=button],a,[role=link],[role=menuitem],[role=tab]') && R(e)[2] > 0 && plain(e));
  while (pool.length && used.has(pool[0])) pool.shift(); return pool.shift() || null; };
const tx = s => (s || '').replace(/\s+/g, ' ').trim().slice(0, 160);
const BTN = 'button,a[href],[role=button],[role=link],[onclick],input[type=button],input[type=submit]';
const FIELD = 'textarea,input:not([type]),input[type=text],input[type=search],input[type=email],input[type=url],input[type=number],[contenteditable=true],[contenteditable=""]';
const ownText = p => { let s = '', n; const w = document.createTreeWalker(p, NodeFilter.SHOW_TEXT);
  while ((n = w.nextNode())) { if (!(n.parentElement && n.parentElement.closest(BTN))) s += n.textContent; if (s.length > 200) break; }
  return /[\p{L}\p{N}]/u.test(s); };
const sigOf = p => p.tagName + '.' + (typeof p.className === 'string' ? p.className.trim() : '');
const repeated = p => { const par = p.parentElement; if (!par) return false; const k = sigOf(p);
  for (const x of Array.from(par.children)) if (x !== p && sigOf(x) === k) return true; return false; };
// the row / group a control belongs to: the nearest ancestor that is a list row, repeats, carries
// data text, holds a field, or holds another control (a toolbar of one icon goes one level up)
const rowOf = e => { let p = e.parentElement;
  for (let d = 0; p && d < 6; p = p.parentElement, d++) {
    if (p === document.body || p === document.documentElement) break;
    if (p.matches('li,tr,[role=row],[role=listitem],[role=dialog],dialog,form,fieldset') || repeated(p) || ownText(p)
        || p.querySelector(FIELD) || p.querySelectorAll(BTN).length >= 2) return p; }
  return e.parentElement; };
const cn = e => typeof e.className === 'string' ? e.className : (e.getAttribute('class') || '');
const ev = (e, c) => { const out = []; const add = (k, v) => { v = tx(v); if (v) out.push([k, v]); };
  const A = n => e.getAttribute(n);
  for (const at of Array.from(e.attributes)) {
    if (/^on[a-z]+$/i.test(at.name)) add('onclick', at.value);
    else if (/^(ng-click|v-on:click|@click|x-on:click|wire:click|hx-(get|post|put|patch|delete)|data-action|data-command|data-bs-target|data-target|data-method|formaction|data-confirm)$/i.test(at.name)) add('action', at.value);
  }
  const h = A('href') || ''; if (/^javascript:/i.test(h)) add('href', h);
  ['data-testid', 'data-test', 'data-test-id', 'data-cy', 'data-qa', 'data-e2e'].forEach(n => add('testid', A(n)));
  ['data-original-title', 'data-bs-original-title', 'data-tooltip', 'data-tip', 'data-title', 'data-hint', 'data-balloon', 'mattooltip', 'ng-reflect-message', 'ptooltip', 'tooltip', 'aria-description', 'data-label'].forEach(n => add('tip', A(n)));
  const db = A('aria-describedby'); if (db) db.split(/\s+/).forEach(i => { const d = document.getElementById(i); if (d) add('tip', d.textContent); });
  add('id', e.id); add('name', A('name'));
  if (e.tagName === 'INPUT' || e.tagName === 'BUTTON') add('value', A('value'));
  add('cls', cn(e));
  let k = 0;
  for (const c of Array.from(e.querySelectorAll('*'))) { if (++k > 30) break;
    const tg = c.tagName.toLowerCase();
    add('icon', cn(c));
    ['data-icon', 'data-lucide', 'data-feather', 'svgicon', 'fonticon'].forEach(n => add('icon', c.getAttribute(n)));
    if (/icon/.test(tg)) { add('icon', c.getAttribute('name')); add('icon', c.getAttribute('icon')); }
    if (tg === 'use') add('icon', c.getAttribute('href') || c.getAttribute('xlink:href'));
    if (tg === 'img') { add('icon', (c.getAttribute('src') || '').split(/[?#]/)[0].split('/').pop()); add('title', c.getAttribute('alt')); }
    if (tg === 'title') add('title', c.textContent);
    add('title', c.getAttribute('title')); add('title', c.getAttribute('aria-label'));
  }
  if (e.tagName === 'IMG') add('icon', (A('src') || '').split(/[?#]/)[0].split('/').pop());
  add('lig', (e.textContent || '').slice(0, 40));
  if (/(^|[\s_-])(danger|destructive|error)([\s_-]|$)/i.test(cn(e))) add('danger', 'danger');
  if ((e.type === 'submit' || A('type') === 'submit') && e.form) add('submit', 'submit');
  if (c && c !== document.body && c !== document.documentElement) { const f = c.querySelector(FIELD);
    if (f) add('input', [f.tagName.toLowerCase(), f.getAttribute('placeholder'), f.getAttribute('name'), f.id, f.getAttribute('aria-label')].filter(Boolean).join(' ')); }
  return out; };
const ctxOf = (e, c) => { if (!c) return ['', -1];
  const k = cn(c).trim();
  const nm = c.tagName.toLowerCase() + (c.id ? '#' + c.id : '') + (k ? '.' + k.split(/\s+/).slice(0, 3).join('.') : '');
  return [nm.replace(/\d+/g, '').slice(0, 100), Array.from(c.querySelectorAll(BTN)).indexOf(e)]; };
const res = [];
for (const t of T) { const e = t[1] === null ? byOrder() : byBox(t.slice(1));
  if (!e) { res.push({ref: t[0], m: 0}); continue; } used.add(e);
  const row = rowOf(e); const c = ctxOf(e, row);
  res.push({ref: t[0], m: 1, tag: e.tagName.toLowerCase(), ev: ev(e, row), ctx: c[0], slot: c[1]}); }
return JSON.stringify(res);
})()"""
HINT_CACHE = {}                      # snapshot sha -> hints (in-process: `CS run` takes many snapshots)
HINT_TARGETS_MAX = 160


def hints_path(snapshot_path):
    return snapshot_path + ".hints.json"


def _snap_sha(text):
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]


def compute_hints(session, snapshot_path, text=None):
    """One eval: DOM evidence of every unnamed control of this snapshot -> sidecar
    `<snapshot>.hints.json` {sha, hints: {ref: {label, verb, src}}}. Never raises."""
    side = hints_path(snapshot_path)
    try:
        if text is None:
            text = open(snapshot_path, encoding="utf-8", errors="replace").read()
        sha = _snap_sha(text)
        hints = HINT_CACHE.get(sha)
        if hints is None:
            els = parse_snapshot(text, hints={})
            targets = [e for e in els if e.get("ref") and (e.get("synthetic") or is_unnamed(e)
                       or (e["role"] == "clickable" and not e.get("name")))][:HINT_TARGETS_MAX]
            hints = {}
            got = {}
            if targets and session:
                tl = [[e["ref"], *([round(x, 1) for x in e["box"]] if e.get("box") else [None])] for e in targets]
                rc, out = pw(session, "eval", HINT_JS.replace("__TARGETS__", json.dumps(tl)), timeout=30)
                for it in (extract_json_array(out or "") or []):
                    if isinstance(it, dict) and it.get("ref"):
                        got[it["ref"]] = it
            for e in targets:
                base = dict(e)
                if e.get("synthetic"):
                    base["name"] = e.get("aname", "")
                    base["synthetic"] = False
                it = got.get(e["ref"]) or {}
                label, verb = derive_label(base, it.get("ev") if it.get("m") else None,
                                           it.get("ctx", ""), it.get("slot", -1))
                if label:
                    hints[e["ref"]] = {"label": label, "verb": verb, "matched": bool(it.get("m")),
                                       "ctx": it.get("ctx", "")}
            if len(HINT_CACHE) > 64:
                HINT_CACHE.clear()
            HINT_CACHE[sha] = hints
        with open(side, "w", encoding="utf-8") as fh:
            json.dump({"sha": sha, "hints": hints}, fh, ensure_ascii=False)
        return hints
    except Exception as ex:                # the crawl never stops for a hint
        try:
            with open(side, "w", encoding="utf-8") as fh:
                json.dump({"sha": "", "hints": {}, "error": str(ex)[:200]}, fh)
        except OSError:
            pass
        return {}


def read_snapshot(path, session=None):
    """parse_snapshot(file) with the sidecar names of unnamed controls. Without a valid sidecar
    and with a session, the hints are computed now (the page must still be the snapshot's)."""
    text = open(path, encoding="utf-8", errors="replace").read()
    hints = None
    try:
        side = json.load(open(hints_path(path), encoding="utf-8"))
        if side.get("sha") == _snap_sha(text):
            hints = side.get("hints") or {}
    except (OSError, ValueError):
        pass
    if hints is None:
        hints = HINT_CACHE.get(_snap_sha(text))
    if hints is None and session:
        hints = compute_hints(session, path, text)
    return parse_snapshot(text, hints)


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
    if SYSTEM_KILL_RE.search(name):
        return "system_kill"
    if el["role"] == "link" and el.get("url") and not el["url"].startswith(("#", "javascript:")) \
            and SYSTEM_PAGE_RE.search(urlsplit(urljoin(base_url, el["url"])).path):
        return "system_kill"              # the link opens (or runs) the wipe page
    if el["role"] != "link" and base_url and not CLOSE_RE.match(name) and el["region"] != "chrome":
        bu = urlsplit(base_url)
        if SYSTEM_PAGE_RE.search(bu.path) or SYSTEM_PAGE_RE.search("/" + bu.fragment.lstrip("#/").split("?")[0]):
            return "system_kill"          # a button on the wipe page itself ("Reset / OK / Run")
    if el.get("synthetic") and el.get("hint") in ("next", "previous"):
        return "paginate"                 # an arrow icon: next/previous page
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
    if has_fields and SUBMIT_RE.search(name) and not OPENS_PAGE_RE.match(name.strip()) \
            and not CLOSE_RE.match(name) and el["role"] not in ("menuitem", "tab", "link"):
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


def defer_wipe(S, a, why):
    """v3.1.4: a whole-application wipe (RESET DB, /resetData.php, its confirm dialog) is not blocked:
    it runs at the very end of the run, after every other action and before the logout, so it
    cannot destroy the data the rest of the crawl works on. `init --block-system-reset` skips it
    instead; `--allow-system-reset` runs it where it is met."""
    aid = a["id"]
    S.remove_everywhere(aid)
    if S.m.get("block_system_reset"):
        a["status"], a["reason"] = "skipped", "blocked_system"
        S.log_issue(aid, "blocked_system", why + ": skipped (init --block-system-reset)")
        return
    same = next((b["id"] for b in S.d["actions"].values() if b.get("system_kill") and b["id"] != aid
                 and b.get("token") and b.get("token") == a.get("token")
                 and b["status"] in ("deferred_terminal", "pending", "running", "done")), None)
    if same:                               # the same footer link / button on every screen: once
        a["status"], a["reason"] = "dup", same
        return
    a["status"], a["system_kill"] = "deferred_terminal", True
    if aid not in S.d["terminal"]:
        S.d["terminal"].append(aid)
    S.event("system_deferred", action=aid, why=why[:120])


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
    in_flow = bool(flow) and m["strategy"] in ("bfs_dfs", "dfs", "coverage")
    in_late = m["phase"] in ("late",)
    sib_count, created, to_stack = {}, [], []
    sib_first = {}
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
        if el.get("synthetic"):
            a["synthetic"], a["hint"] = True, el.get("hint", "")
        if el.get("reveal"):
            # a hover-only row control belongs to THIS screen: the DOM scan of another screen (a
            # single-page app keeps hidden views in the DOM) must not register it there again
            a["reveal"] = True
            d["global_seen"].setdefault(
                f"hidden|{'link' if el['role'] == 'link' else 'button'}|{norm_name(el['name'])}", sid)
        d["actions"][aid] = a
        st["actions"].append(aid)
        created.append(aid)
        stats["new"] += 1
        # ---- filters ------------------------------------------------
        if kind == "out_of_scope":
            a["status"] = "skipped"; a["reason"] = "out_of_scope"; stats["out_of_scope"] += 1
            continue
        if kind == "system_kill" and not m.get("allow_system_reset"):
            defer_wipe(S, a, "resets/wipes the whole application data")
            continue
        # page chrome learned from repetition: the same control (role + name) seen on screens of
        # 3+ different URL templates is a toolbar/menu item (SPAs often have no banner landmark)
        nm_ = el["name"] or ""
        wizard = bool(FLOW_RE.search(nm_)) and not (OPENS_PAGE_RE.match(nm_.strip()) or MENU_RE.search(nm_))
        boxed = bool(el.get("box"))
        if el["role"] != "link" and el["region"] != "chrome" and nm_ and not wizard and \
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
        sib_first.setdefault(skey, aid)
        if sib_count[skey] > m["limits"]["sibling_keep"]:
            a["status"] = "sibling"; stats["sibling"] += 1
            d["actions"][sib_first[skey]]["rows"] = True   # repeated per row: a row control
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
    if m.get("login_url_re") and not m.get("logged_out") and re.search(m["login_url_re"], base_url, re.I) \
            and m.get("strategy") == "coverage":
        n_ = 0
        for x in created:
            b = d["actions"][x]
            if b["status"] in ("pending",):
                S.remove_everywhere(x)
                b["status"] = "skipped"; b["reason"] = "login_form_skipped"; n_ += 1
        if n_:
            S.event("login_page_skipped", state=sid, actions=n_)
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
        print("NOTE best_first is now called coverage")
        args.strategy = "coverage"
    d = {
        "version": VERSION,
        "meta": {
            "run_id": args.run_id or ("r" + datetime.now().strftime("%Y%m%d-%H%M%S")),
            "role": args.role, "rank": args.rank, "target": args.target,
            "scope": [s.strip() for s in args.scope.split(",") if s.strip()],
            "strategy": args.strategy, "destructive": args.destructive,
            "allow_password_change": args.allow_password_change or args.destructive == "free",
            # v3.1.4: free mode blocks nothing: account deletion runs too (the very last action)
            "allow_account_delete": bool(args.allow_account_delete) or (
                args.destructive == "free" and not getattr(args, "keep_account", False)),
            "allow_system_reset": bool(getattr(args, "allow_system_reset", False)),
            "block_system_reset": bool(getattr(args, "block_system_reset", False)),
            "lab_captcha": args.lab_captcha, "epsilon": args.epsilon,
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
        "help": [], "goals": {}, "bandit": {}, "exec_keys": {},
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
                els = read_snapshot(snap)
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
    elements = read_snapshot(snapshot_path, m.get("session"))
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
        learn_outcome(S, a, result)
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
        if not flow and a["kind"] == "flow" and m["strategy"] in ("bfs_dfs", "coverage") and not a.get("chrome") \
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
        "hidden_area": bool(a and (a.get("hidden_route") or (from_state or {}).get("hidden_area"))),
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
            els = read_snapshot(args.snapshot, S.m.get("session"))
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
            elif kind == "system_kill" and not S.m.get("allow_system_reset"):
                defer_wipe(S, a, "resets/wipes the whole application data")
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
        if (d["actions"].get(pa) or {}).get("role") == "goal":
            # reached while the agent worked on an API target: that work has no control to click
            # again, so this screen is opened by its own address (v3.1.4)
            break
        chain.append(pa)
        cur = d["actions"][pa]["state"]
        guard += 1
    anchor = d["states"][cur]
    return {"target": sid, "anchor_state": cur, "anchor_url": anchor["url"],
            "replay": list(reversed(chain))}


def late_key(d, x):
    """Late-phase order: edits first; then deletes from the DEEPEST screens up (a vuln page before
    the project page that holds it: deleting a parent takes its children's pages with it); on one
    screen the row deletes (icon controls: a comment, an attachment) before the screen's own
    Delete; bulk last (v3.1.2 / v3.1.3)."""
    a = d["actions"][x]
    st = d["states"].get(a["state"]) or {}
    bucket = {"modify": 0, "destructive": 1, "bulk": 2}.get(a["kind"], 1)
    row = a.get("synthetic") or a.get("reveal") or a.get("rows")     # v3.1.4: hover/repeated row controls too
    return (bucket, -int(st.get("depth") or 0), a["state"], 0 if row else 1, a.get("created") or "")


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
                if lst == "queue" and m["strategy"] == "coverage":
                    aid = pick_scored(S)
                else:
                    aid = pop_valid(lst, from_end)
                if aid:
                    a = d["actions"][aid]
                    if a["kind"] == "flow" and not d["active_flow"] and m["strategy"] in ("bfs_dfs", "coverage"):
                        a["flow_root"] = True
                    return aid
            if m["strategy"] == "coverage" and not m.get("residual_done"):
                # the queue is empty: API targets from the client-side code that no action has hit
                # yet become goal tasks for the agent (handled before the terminal phase)
                m["residual_done"] = True
                queue_residual_goals(S)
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
        d["late"].sort(key=lambda x: late_key(d, x))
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
            x = d["late"][0]
            ax = d["actions"][x]
            if ax["status"] == "deferred_late" and ax["kind"] in ("destructive", "bulk"):
                # an edit of the same screen that has not run yet goes first: once the record is
                # deleted its edit control is gone (v3.1.1)
                first = [y for lst in ("stack", "queue", "low", "waiting") for y in d[lst]
                         if d["actions"][y]["state"] == ax["state"] and d["actions"][y]["status"] in ("pending", "waiting")
                         and (d["actions"][y]["kind"] == "modify" or (d["actions"][y].get("synthetic")
                                                                     and d["actions"][y]["kind"] == "click"))]
                if first:
                    y = first[0]
                    S.remove_everywhere(y)
                    d["actions"][y]["status"] = "pending"
                    S.event("edit_before_delete", edit=y, delete=x)
                    return y
            d["late"].pop(0)
            if ax["status"] == "deferred_late":
                ax["status"] = "pending"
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

    if m["phase"] == "terminal" and [x for x in d.get("help", []) if x in d["actions"]] \
            and not m.get("help_waived"):
        return "__HELP__"

    if m["phase"] == "terminal" and not m.get("late_reloop"):
        # deletes / screens registered after the late phase (HELP work, screens opened in the terminal
        # phase) would never run: one more round crawl -> final pass -> late before the terminal
        # actions, once (v3.1.1)
        late_left = [x for x in d["late"] if d["actions"][x]["status"] == "deferred_late"]
        crawl_left = [x for lst in ("stack", "queue", "low") for x in d[lst] if d["actions"][x]["status"] == "pending"]
        wait_left = [x for x in d["waiting"] if d["actions"][x]["status"] in ("waiting", "inactive_unknown")]
        if late_left or crawl_left or wait_left:
            m["late_reloop"] = True
            m["phase"] = "crawl" if (crawl_left or wait_left) else "late"
            if m["phase"] == "late":
                d["late"].sort(key=lambda x: late_key(d, x))
            S.event("phase", phase=m["phase"], reason="items left before the terminal phase",
                    late=len(late_left), pending=len(crawl_left), waiting=len(wait_left))
            return pick_next(S)

    if m["phase"] == "terminal":
        order = []
        for x in d["terminal"]:
            a = d["actions"][x]
            if a["status"] != "deferred_terminal":
                continue
            said = a["name"] + " " + (a.get("dialog") or "")     # an icon's confirm text counts too
            if ACCOUNT_KILL_RE.search(said) and not m.get("allow_account_delete"):
                a["status"] = "skipped"; a["reason"] = "terminal_not_allowed"
                S.log_issue(x, "terminal_not_allowed", "account deletion/deactivation is never executed")
                continue
            if PASSWORD_RE.search(said) and not m["allow_password_change"]:
                a["status"] = "skipped"; a["reason"] = "terminal_not_allowed"
                S.log_issue(x, "terminal_not_allowed", "password change disabled (allow_password_change=false)")
                continue
            order.append(x)
        # logout-like strictly last, and only ONE logout is executed per run
        said_ = lambda x: d["actions"][x]["name"] + " " + (d["actions"][x].get("dialog") or "")
        kills = [x for x in order if ACCOUNT_KILL_RE.search(said_(x))]
        wipes = [x for x in order if d["actions"][x].get("system_kill") and x not in kills]
        non_logout = [x for x in order if not LOGOUT_RE.search(said_(x)) and x not in kills and x not in wipes]
        non_logout += wipes             # whole-application wipes: after everything else, before the logout
        logouts = [x for x in order if LOGOUT_RE.search(said_(x))]
        for extra in logouts[1:] + kills[1:]:
            d["actions"][extra]["status"] = "dup"; d["actions"][extra]["reason"] = (logouts or kills)[0]
        # allowed account deletion: after the logout (relogin in between), the very last action
        seq = non_logout + logouts[:1] + kills[:1]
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
                if a["kind"] in ("terminal", "out_of_scope", "system_kill") or a.get("system_kill") or (
                        a["kind"] in ("destructive", "modify", "bulk") and m.get("destructive") != "free"):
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
        if aid == "__HELP__":
            print(json.dumps({"cmd": "HELP", "phase": S.m["phase"], "pending": len(d.get("help", [])),
                              "hint": "actions the engine handed to you are waiting: run `help` until it says "
                                      "NO_HELP, then `run` again"}, ensure_ascii=False))
            return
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
    if not cands and a.get("synthetic") and a.get("hint"):
        # an icon control whose context noun changed (the list became empty, a dialog...): same function
        cands = [e for e in elements if e.get("synthetic") and e["role"] == a["role"] and e.get("hint") == a["hint"]]
    if not cands and not (a.get("name") or "").strip():
        # ledger written before v3.1 (unnamed control recorded with an empty name)
        cands = [e for e in elements if e["role"] == a["role"] and e.get("synthetic") and not e.get("aname")]
    if not cands:
        return None, []
    el = cands[min(a.get("nth", 0), len(cands) - 1)]
    if not el.get("ref") and not el.get("reveal"):   # disabled copy without a ref: prefer a usable one
        el = next((c for c in cands if c.get("ref") or c.get("reveal")), el)
    return el, cands


def cmd_locate(args):
    S = Store(args.out)
    with S.locked(write=False) as S:
        a = S.d["actions"].get(args.action)
        if not a:
            die(f"unknown action {args.action}")
        els = read_snapshot(args.snapshot, S.m.get("session"))
        el, cands = find_element(els, a)
        if el:
            if not el.get("ref") and el.get("reveal"):
                # shown only on hover: hover the row (engine), or click it from the DOM
                print(f"REVEAL {el['reveal']} candidates={len(cands)}")
                return
            print(f"REF {el['ref'] or '-'}" + (" DISABLED" if el["disabled"] or not el["ref"] else "") +
                  f" candidates={len(cands)}")
            return
        names = [e["name"] for e in els if e["role"] == a["role"]]
        close = difflib.get_close_matches(a["name"], names, n=5, cutoff=0.5)
        print(f"NOTFOUND {a['role']} \"{a['name']}\" closest={json.dumps(close, ensure_ascii=False)}"
              + (" (was hidden: reveal it first)" if a.get("hidden") else ""))


def cmd_inputs(args):
    els = read_snapshot(args.snapshot)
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
        # v3.1.4: nothing of the target is dropped any more (assets, socket.io, fonts...): an asset
        # is only flagged, so it does not count as a discovery for the crawl's own learning
        if not host_in_scope(host, m["scope"]) or path.startswith(GUARD_PROBE):
            continue
        asset = is_static(path, method)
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
                              "actions": [aid] if aid else [],
                              "source": "runtime-asset" if asset else
                                        "runtime-hidden-route" if a and (a.get("hidden_route") or (
                                  d["states"].get(a["state"]) or {}).get("hidden_area")) else "runtime",
                              "detail_file": None if asset else f"req/{khash}.txt",
                              "flow": a.get("flow") if a else None}
            if asset:
                d["apis"][key]["asset"] = True
                continue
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
    els = read_snapshot(snap)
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
              f"flow={(d['active_flow'] or {}).get('name')} resources={json.dumps(d['resources'])} "
              f"help={len([x for x in d.get('help', []) if x in d['actions']])} "
              f"targets_missing={len(missing_goals(d))}/{len(d.get('goals', {}))}")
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
            if not host_in_scope(host, m["scope"]):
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
    if argv[0] == "state-save" and len(argv) > 1:
        rc, _ = _run_echo(cmd, env)
        if rc == 0:
            n = dump_session_storage(session, argv[1])
            print(f"sessionStorage: {n} item(s) saved next to the state file (restored by `relogin`)")
        sys.exit(rc)
    if argv[0] in POINTER_CMDS or argv[0] in LOAD_CMDS:
        rc = pw_with_overlay_guard(session, argv, cmd, env)
        sys.exit(rc)
    try:
        p = subprocess.run(cmd, env=env)
    except FileNotFoundError:
        die("playwright-cli not found in PATH")
    if argv[0] == "snapshot" and p.returncode == 0:
        fn = next((x.split("=", 1)[1] for x in argv if x.startswith("--filename=")), None)
        if fn and os.path.exists(fn):
            # the agent's own snapshot gets the same names for icon-only controls as the engine's
            hs = compute_hints(session, fn)
            if hs:
                print(f"icon controls named: {len(hs)} (see `CS locate`)")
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
            closed = dismiss_overlays(session, force=True)
            if closed:
                print(f"OVERLAY closed after load: {', '.join(closed)}. Refs above are stale: take a new snapshot.")
        return rc
    if rc != 0 and INTERCEPT_RE.search(out or ""):
        closed = dismiss_overlays(session, force=True)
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


PW_STATS = {}


def pw(session, *argv, timeout=60):
    cmd = ["playwright-cli", f"-s={session}", *pw_argv(argv, pw_env())]
    t_ = time.time()
    rc, out = _pw_raw(cmd, timeout)
    k = argv[0] if argv else "?"
    if k == "eval" and len(argv) > 1 and os.environ.get("CRAWL_PROFILE"):
        k = "eval:" + re.sub(r"[^A-Za-z.]", "", str(argv[1]))[:14]
    st_ = PW_STATS.setdefault(k, [0, 0.0])
    st_[0] += 1; st_[1] += time.time() - t_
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
    try:
        os.unlink(hints_path(path))          # a sidecar always belongs to its own snapshot
    except OSError:
        pass
    rc, out = pw(session, "snapshot", "--boxes", f"--filename={path}")
    if rc != 0 or not os.path.exists(path):
        rc, out = pw(session, "snapshot", f"--filename={path}")
    if os.path.exists(path):
        compute_hints(session, path)          # names of the icon-only controls (one eval, if any)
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


OVERLAY_MISSES = [0]


def dismiss_overlays(session, settle=1.0, rounds=3, force=False):
    """Close modal overlays that cover the page. Returns the labels clicked
    ('Escape' when an overlay had no recognisable close button).
    After 4 page loads in a row without an overlay only every 4th load is checked."""
    OVERLAY_MISSES[0] += 1
    if OVERLAY_MISSES[0] > 4 and OVERLAY_MISSES[0] % 4 and not force:
        return []
    done = []
    for _ in range(rounds):
        rc, out = pw(session, "eval", OVERLAY_JS)
        res = extract_json_array(out or "")
        if not isinstance(res, list) or len(res) < 2 or not res[0]:
            break
        OVERLAY_MISSES[0] = 0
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
        els = read_snapshot(snapshot_path)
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
    # `--static` lists every request (API calls + page navigations + assets; assets are dropped by
    # is_static): one browser call instead of two. Older playwright-cli: plain `requests`.
    rc, reqs = pw(session, "requests", "--static", f"--filter={scope_re}")
    if rc != 0 or re.search(r"unknown option|error: option", reqs or "", re.I):
        rc, reqs = pw(session, "requests", f"--filter={scope_re}")
    if re.search(r"static requests? (are )?not shown", reqs, re.I):
        # newer playwright-cli hides page navigations (form POST + 302, links) as "static";
        # in server-rendered apps those ARE the API. Assets are dropped by STATIC_EXT_RE.
        rc2, reqs2 = pw(session, "requests", "--static", f"--filter={scope_re}")
        if rc2 == 0 and any(REQ_LINE_RE.match(x) for x in (reqs2 or "").splitlines()):
            reqs = reqs2
    if dialog_open(reqs):
        dm = re.search(r'"(alert|confirm|prompt|beforeunload)" dialog with message "([^"\n]*)"', reqs or "")
        print(f"DIALOG_OPEN [{dm.group(1) if dm else '?'}] \"{(dm.group(2) if dm else '')[:200]}\" "
              "a browser dialog blocks the page. Accept it only in the late phase "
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
    # 2) where are we? (the snapshot output names the page URL: one browser call less)
    snap = os.path.join(out, "snaps", f"{args.action or 'root'}.yaml")
    ok, snapout = take_snapshot(session, snap)
    mu = re.search(r"Page URL:\s*(\S+)", snapout or "")
    url = mu.group(1) if mu and ok else current_url(session)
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
        ok, snapout = take_snapshot(session, snap)
    # 3) snapshot + register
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
    # 4a) form inventory (screens that are new or got new controls, e.g. a dialog)
    if sid and not args.no_dom_scan and (res == "NEW" or info.get("refreshed") or not args.action):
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
    with S.locked(write=False) as Sb:
        before = (Sb.d["states"].get(Sb.d.get("at") or "") or {}).get("url") or ""
    if not before:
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
            el, _ = find_element(read_snapshot(cur), a)
        if not el:                          # menus/drawers animate: look once more
            time.sleep(max(1.5, settle * 2))
            take_snapshot(session, cur)
            el, _ = find_element(read_snapshot(cur), a)
        if not el or not el.get("ref"):
            print(f"MISMATCH replay step {step} ({a['role']} \"{a['name']}\") not found. "
                  f"Try `relogin` and restore again; if it still fails: fail <A> --reason restore_failed")
            return
        pw(session, "click", el["ref"])
        time.sleep(settle)
        pw(session, "requests", "--clear")
    _, sout = take_snapshot(session, cur)
    mu = re.search(r"Page URL:\s*(\S+)", sout or "")
    url = (mu.group(1) if mu else current_url(session)) or plan["anchor_url"]
    # single-page apps render after the URL changes: if the target control is not there yet, give
    # the page one more settle period before comparing
    with S.locked(write=False) as Sw:
        want = Sw.d["actions"].get(args.action) if args.action else None
        same_tpl = url_tpl(url) == Sw.d["states"][plan["target"]]["url_tpl"]
    el0 = None
    if want and same_tpl:
        el0, _ = find_element(read_snapshot(cur), want)
    if not same_tpl or (want and not el0):      # navigation or rendering not finished yet
        time.sleep(max(1.5, settle * 2))
        _, sout = take_snapshot(session, cur)
        mu = re.search(r"Page URL:\s*(\S+)", sout or "")
        url = (mu.group(1) if mu else current_url(session)) or url
    with S.locked() as S2:
        st = S2.d["states"][plan["target"]]
        toks = {token(e, url) for e in read_snapshot(cur)}
        j = jaccard(toks, st["tokens"])
        ok = (url_tpl(url) == st["url_tpl"] and j >= 0.85) or j >= 0.93
        how = "MATCH"
        if not ok and args.action and args.action in S2.d["actions"] and url_tpl(url) == st["url_tpl"]:
            # data on the page changed since the first visit (new rows, open panel...):
            # accept if we are on the same address and the control we need is there
            el, _ = find_element(read_snapshot(cur),
                                 S2.d["actions"][args.action])
            if el:
                ok, how = True, "MATCH_BY_ELEMENT"
        refreshed = 0
        if ok:
            S2.d["at"] = args.to
            tsid = S2.d["states"][args.to].get("alias_of") or args.to
            refreshed = refresh_state(S2, tsid, url,
                                      read_snapshot(cur))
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
        save_browser_state(session, auth)


def overlay_session(args):
    try:
        with Store(args.out).locked(write=False) as S0:
            return S0.m["session"], S0.m["settle"]
    except SystemExit:
        return (os.environ.get("ARTEX_CRAWL_SESSION") or "default"), 1.0


def cmd_overlay(args):
    """Close a modal overlay that blocks the page (click intercepted, snapshot shows only a dialog)."""
    session, settle = overlay_session(args)
    closed = dismiss_overlays(session, settle, force=True)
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
                if dismiss_overlays(session, settle, force=True):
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
    if restore_session_storage(session, auth):          # basket ids, wizard state... (reloads the page)
        time.sleep(settle)
    closed = dismiss_overlays(session, settle, force=True)
    if closed:
        print(f"OVERLAY closed after load: {', '.join(closed)}")
    cur = os.path.join(out, "snaps", "current.yaml")
    _, sout = take_snapshot(session, cur)
    mu = re.search(r"Page URL:\s*(\S+)", sout or "")
    url = (mu.group(1) if mu else current_url(session)) or target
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
        if a.get("role") != "link" or not href or href.startswith(("#", "javascript:", "mailto:", "tel:")) \
                or a.get("route"):
            continue
        base = (d["states"].get(a["state"]) or {}).get("url") or m["target"]
        full = href if re.match(r"^https?://", href) else urljoin(base, href)
        sch, host, path, query, frag = url_parts(full)
        if not host_in_scope(host, m["scope"]):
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
            elif b["status"] == "help":
                b["status"] = "failed"
                b["reason"] = "goal_not_reached" if b["kind"] == "goal" else "needs_agent"
                S.log_issue(x, b["reason"], "HELP item never handled: " + b.get("help_why", "")[:300])
        d["help"] = []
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
        hid = [k for k, v in apis if v.get("source") == "runtime-hidden-route"]
        if hid:
            L.append(f"- Endpoints first sent from pages that no UI link leads to (SPA routes read from the "
                     f"client JS, source `runtime-hidden-route`): {len(hid)}")
        goals = d.get("goals", {})
        if goals:
            miss = missing_goals(d)
            L.append(f"- API targets read from the client-side JavaScript: {len(goals)}; reached by UI actions: "
                     f"{len(goals) - len(miss)}; never sent: {len(miss)}")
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
        if goals and miss:
            L.append("\n## API targets never sent by the UI\n")
            L.append("Strings in the client-side code that look like API paths. Not proof that an endpoint "
                     "exists or is reachable for this role; listed for the authorization tests.\n")
            for k in sorted(miss)[:60]:
                L.append(f"- `{k}`")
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
        if not prev or (not prev.startswith("runtime") and r["source"].startswith("runtime")):
            found[k] = r["source"]
    tset = {(mth, rt) for mth, rt, _ in truth}
    rows, captured, seen = [], 0, 0
    for mth, rt, orig in truth:
        src = found.get((mth, rt))
        if src and src.startswith("runtime"):
            captured += 1; mark = "CAPTURED"
        elif src:
            seen += 1; mark = f"SEEN ({src})"
        else:
            mark = "MISSING"
        rows.append((mark, mth, orig))
    extra = sorted(k for k in found if k not in tset and found[k].startswith("runtime"))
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
# --------------------------------------------------------------------------
# v3: coverage-guided engine
#
#   recon   -> API targets and SPA routes read from the client-side JavaScript the
#              browser already loaded (they guide the crawl; an API only counts once a
#              real UI action sends it)
#   run     -> the engine: next -> navigate -> execute by kind (click, form, search,
#              select, toggle, confirm dialogs) -> harvest -> learn, with no model turn
#              per action. What it cannot do goes to the HELP list and the engine moves
#              on to other actions.
#   help    -> hands the agent one HELP item at a time (same output as `step`)
#   release -> the worker ends: free the ledger for the next worker at once
# --------------------------------------------------------------------------
API_HINT_RE = re.compile(r"(^|/)(api|rest|graphql|gql|rpc|ajax|v\d+|b2b|services?|backend|oauth2?|admin)(/|$)",
                         re.I)
ROUTE_OK_RE = re.compile(r"^[A-Za-z0-9_\-./]{1,80}$")
HELP_CAP = 40
RESIDUAL_CAP = 12

RECON_JS = (
    "(async () => { const origin = location.origin;"
    " const srcs = new Set([...document.scripts].map(s => s.src).filter(Boolean));"
    " try { for (const e of performance.getEntriesByType('resource'))"
    " if (e.initiatorType === 'script' || /\\.m?js(\\?|$)/.test(e.name)) srcs.add(e.name); } catch (e) {}"
    " const lits = new Map(), routes = new Set(); let n = 0, bytes = 0;"
    " const LIT = /([\"'`])((?:https?:\\/\\/[^\"'`\\s]{1,80})?\\/?[A-Za-z0-9_\\-.~%]+(?:\\/[A-Za-z0-9_\\-.~%:{}$]*)+)\\1/g;"
    " const RT = /\\bpath\\s*[:=]\\s*([\"'`])([^\"'`]{0,80})\\1/g;"
    " const METH = /\\.(get|post|put|patch|delete|head)\\s*(?:<[^>]{0,40}>)?\\s*\\(\\s*$/i;"
    " const METH2 = /method\\s*:\\s*[\"'`](GET|POST|PUT|PATCH|DELETE)[\"'`]/i;"
    " for (const src of srcs) { let u; try { u = new URL(src, location.href); } catch (e) { continue; }"
    " if (u.origin !== origin) continue; let t;"
    " try { const r = await fetch(u.href, {cache: 'force-cache', credentials: 'same-origin'}); t = await r.text(); }"
    " catch (e) { continue; } if (!t || t.length > 15e6) continue; n++; bytes += t.length; let m; LIT.lastIndex = 0;"
    " while ((m = LIT.exec(t)) && lits.size < 3000) { const p = m[2];"
    " if (p.length < 3 || p.length > 160 || /\\s/.test(p)) continue;"
    " const before = t.slice(Math.max(0, m.index - 160), m.index); const after = t.slice(m.index, m.index + 200);"
    " let meth = ''; const mm = METH.exec(before.replace(/\\s+$/, '').replace(/(this\\.)?[\\w$.]+\\s*\\+\\s*$/, ''));"
    " if (mm) meth = mm[1].toUpperCase(); else { const m2 = METH2.exec(after); if (m2) meth = m2[1].toUpperCase(); }"
    " const k = meth + ' ' + p; if (!lits.has(k)) lits.set(k, [meth, p]); }"
    " RT.lastIndex = 0; while ((m = RT.exec(t)) && routes.size < 400) routes.add(m[2]); }"
    " return {scripts: n, bytes, lits: [...lits.values()], routes: [...routes]}; })()"
)
SCRIPT_COUNT_JS = ("(() => { try { return performance.getEntriesByType('resource').filter(e => "
                   "e.initiatorType === 'script' || /\\.m?js(\\?|$)/.test(e.name)).length; } catch (e) { return 0; } })()")


def goal_nouns(path_tpl):
    """Words of a path that name its resource: /api/BasketItems/{id} -> basketitems, basketitem, basket, items."""
    out = set()
    for seg in path_tpl.split("/"):
        if not seg or seg == "{id}" or API_HINT_RE.fullmatch("/" + seg + "/") or re.fullmatch(r"v\d+", seg):
            continue
        for w in [seg] + re.split(r"[-_.]|(?<=[a-z])(?=[A-Z])", seg):
            w = w.lower()
            if len(w) >= 3 and w not in ("api", "rest", "html", "json"):
                out.add(w)
                if w.endswith("s") and len(w) > 4:
                    out.add(w.rstrip("s"))
    return out


def text_words(*parts):
    words = set()
    for p in parts:
        for w in re.split(r"[^a-z0-9]+", (p or "").lower()):
            if len(w) >= 3:
                words.add(w)
                if w.endswith("s") and len(w) > 4:
                    words.add(w.rstrip("s"))
    return words


def goal_matched(g, apis):
    for v in apis.values():
        if g["method"] not in ("ANY", v["method"]):
            continue
        tp = v["path_template"].rstrip("/")
        gp = g["path"].rstrip("/")
        if tp == gp or tp.startswith(gp + "/"):
            return True
    return False


def missing_goals(d):
    return [k for k, g in d.get("goals", {}).items() if not goal_matched(g, d["apis"])]


def learn_outcome(S, a, result):
    """Bandit statistics per action kind (success = the action brought a new API or a new screen)
    and the set of controls already executed somewhere (novelty)."""
    d = S.d
    arm = a.get("kind", "?") + ("|route" if a.get("route") else "")
    st = d.setdefault("bandit", {}).setdefault(arm, [0, 0])
    if a.get("new_apis", 0) > 0 or result == "NEW":
        st[0] += 1
    else:
        st[1] += 1
    rkey = (a.get("role") or "") + "|" + norm_name(a.get("name") or "")
    ek = d.setdefault("exec_keys", {})
    ek[rkey] = ek.get(rkey, 0) + 1


# prior (successes, failures) per kind before anything is learned: writes and flows usually bring
# new APIs, pagination and low-value controls rarely do
KIND_PRIOR = {"submit": (3, 1), "flow": (3, 1), "subgoal": (3, 1), "modify": (2, 1), "nav": (2, 1),
              "search": (2, 1), "select": (1, 2), "toggle": (1, 2), "paginate": (1, 3), "low": (1, 3)}


def pick_scored(S):
    """Coverage strategy: pick from the queue by score instead of FIFO order.
    score = 2*thompson(kind) + 2.5*here + 0.5*same template + 1.5*goal + 1*novel + 0.5*consumer - 0.05*depth
    plus an epsilon share of uniformly random picks (randomised crawlers cover more code than
    fixed orders; SoK: State of the Krawlers, USENIX Security 2024)."""
    d, m = S.d, S.m
    d["queue"] = [x for x in d["queue"] if d["actions"][x]["status"] == "pending"]
    cands = d["queue"]
    if not cands:
        return None
    at = d.get("at")
    at_sid = (d["states"].get(at) or {}).get("alias_of") or at
    rng = random.Random(f"{m['run_id']}|{d['counters']['executed']}|{len(cands)}")
    eps = float(m.get("epsilon", 0.15))
    window = cands[:400]
    if rng.random() < eps:
        aid = rng.choice(window)
        d["queue"].remove(aid)
        return aid
    at_tpl = (d["states"].get(at_sid) or {}).get("url_tpl")
    missing = set()
    for k in missing_goals(d)[:200]:
        missing |= goal_nouns(d["goals"][k]["path"])
    bandit, ek = d.get("bandit", {}), d.get("exec_keys", {})
    best, best_score = None, None
    for x in window:
        a = d["actions"][x]
        st = d["states"].get(a["state"]) or {}
        arm = a["kind"] + ("|route" if a.get("route") else "")
        s_, f_ = bandit.get(arm, [0, 0])
        p_s, p_f = KIND_PRIOR.get(a["kind"], (1, 1))
        score = 2.0 * rng.betavariate(p_s + s_, p_f + f_)
        if a["state"] == at_sid or a["state"] == at:
            score += 2.5
        elif a.get("route") or (a["role"] == "link" and a.get("url") and not str(a["url"]).startswith("#")):
            score += 0.8                      # reachable with one goto, no replay
        if at_tpl and st.get("url_tpl") == at_tpl:
            score += 0.5
        if missing and (text_words(a.get("name"), a.get("url"), st.get("url")) & missing):
            score += 1.5
        if (a["role"] + "|" + norm_name(a.get("name") or "")) not in ek:
            score += 1.0
        if st.get("consumer"):
            score += 0.5
        score -= 0.05 * a.get("depth", 0)
        if best_score is None or score > best_score:
            best, best_score = x, score
    d["queue"].remove(best)
    return best


def root_state(d):
    roots = [s for s in d["states"].values() if not s.get("alias_of") and not s.get("parent_action")]
    if not roots:
        return None
    return sorted(roots, key=lambda s: int(re.sub(r"\D", "", s["id"]) or 0))[0]["id"]


def queue_residual_goals(S):
    """API targets nobody reached: one HELP goal task each (at most RESIDUAL_CAP), placed on the screen
    whose address/controls share the most words with the target."""
    d = S.d
    miss = [k for k in missing_goals(d) if d["goals"][k]["method"] != "ANY" or API_HINT_RE.search(d["goals"][k]["path"])]
    # prefer targets with a known method, then shorter (more general) paths
    miss.sort(key=lambda k: (d["goals"][k]["method"] == "ANY", d["goals"][k]["path"].count("/"), k))
    made = 0
    for k in miss:
        if made >= RESIDUAL_CAP:
            break
        g = d["goals"][k]
        wipe = bool(SYSTEM_PATH_RE.search(g["path"])) and not S.m.get("allow_system_reset")
        if wipe and S.m.get("block_system_reset"):
            if not g.get("blocked"):
                g["blocked"] = "blocked_system"
                S.event("goal_blocked", goal=k, reason="blocked_system")
            continue
        nouns = goal_nouns(g["path"])
        if not nouns:
            continue
        best, bs = None, 0
        for sid, st in d["states"].items():
            if st.get("alias_of"):
                continue
            names = [d["actions"][x]["name"] for x in st.get("actions", [])[:80]]
            sc = len(text_words(st.get("url"), *names) & nouns)
            if sc > bs:
                best, bs = sid, sc
        sid = best or root_state(d)
        if not sid:
            continue
        aid = S.nid("A")
        d["actions"][aid] = {
            "id": aid, "state": sid, "role": "goal", "name": f"{g['method']} {g['path']}", "nth": 0,
            "url": None, "region": "main", "pos": 9999, "kind": "goal", "depth": d["states"][sid]["depth"] + 1,
            "status": "help", "reason": "", "needs": [], "retries": 0, "sd": 0, "flow": None,
            "disabled": False, "hidden": False, "new_apis": 0, "result": None, "token": f"goal|{k}",
            "created": now(), "goal": k,
            "help_why": (f"API target {g['method']} {g['path']} (from the client-side code) was never sent by "
                         f"any UI action. Find the UI feature that sends it" +
                         (f", probably around {d['states'][sid]['url']}" if bs else "") + "."),
        }
        d["states"][sid]["actions"].append(aid)
        if wipe:
            # handed to the agent at the very end (before the logout): it may wipe the application
            g["blocked"] = "deferred_terminal"
            d["actions"][aid]["help_why"] = "(very end of the run: this may wipe the application) " + \
                d["actions"][aid]["help_why"]
            defer_wipe(S, d["actions"][aid], f"API target {k} looks like a whole-application wipe")
        else:
            d.setdefault("help", []).append(aid)
        made += 1
    if made:
        S.event("residual_goals", queued=made, missing=len(miss))


def apply_recon(S, data):
    """Turn the recon output into API targets (d['goals']) and route actions on the root screen."""
    d, m = S.d, S.m
    target = m["target"]
    tsch, thost, *_ = url_parts(target)
    origin = f"{tsch}://{thost}"
    new_goals = 0
    for item in data.get("lits", []):
        if not isinstance(item, list) or len(item) != 2:
            continue
        meth, p = (item[0] or "").upper(), str(item[1])
        if p.startswith(("http://", "https://")):
            sch, host, path, *_ = url_parts(p)
            if not host_in_scope(host, m["scope"]):
                continue
            p = path
        if not p.startswith("/"):
            if not API_HINT_RE.search("/" + p):
                continue
            p = "/" + p
        p = p.split("?")[0].split("#")[0]
        if ":" in p or "$" in p or "{" in p or is_static(p, meth or "GET") or len(p) < 3:
            continue
        if not (API_HINT_RE.search(p) or meth):
            continue
        tpl = path_template(p.rstrip("/") or "/")
        key = f"{meth or 'ANY'} {tpl}"
        if key not in d.setdefault("goals", {}):
            d["goals"][key] = {"method": meth or "ANY", "path": tpl, "src": "js"}
            new_goals += 1
    # SPA routes -> one direct-navigation action each, on the root screen
    root = root_state(d)
    new_routes = 0
    if root:
        hash_routing = "#/" in target or any("#/" in (st.get("url") or "") for st in d["states"].values())
        known_tpls = {st["url_tpl"] for st in d["states"].values()}
        linked = set()
        for b in d["actions"].values():
            if b.get("role") == "link" and b.get("url") and not b.get("route"):
                try:
                    linked.add(url_tpl(urljoin((d["states"].get(b["state"]) or {}).get("url") or target, b["url"])))
                except Exception:
                    pass
        rst = d["states"][root]
        for r in data.get("routes", []):
            r = str(r).strip().strip("/")
            if not r or not ROUTE_OK_RE.match(r) or r in ("**",) or ".." in r or r.startswith("engine.io"):
                continue
            if m.get("login_url_re") and re.search(m["login_url_re"], "/" + r, re.I):
                continue
            if SYSTEM_PATH_RE.search("/" + r) and m.get("block_system_reset"):
                continue                       # opening it is a GET: its buttons are deferred (v3.1.4)
            url = (target.split("#")[0] + "#/" + r) if hash_routing else urljoin(origin + "/", r)
            ut = url_tpl(url)
            gk = "route|" + ut
            if gk in d["global_seen"] or ut in known_tpls or ut in linked:
                continue                       # a known screen, or a link on some screen leads there
            d["global_seen"][gk] = True
            name = "route " + re.sub(r"[-_/]+", " ", r).strip()
            el = {"role": "link", "name": name, "url": url, "region": "main", "nth": 0, "pos": 9999,
                  "disabled": False, "box": None}
            kind = classify(el, False, m["scope"], url)
            aid = S.nid("A")
            a = {"id": aid, "state": root, "role": "link", "name": name, "nth": 0, "url": url, "region": "main",
                 "pos": 9999, "kind": "nav" if kind in ("click", "flow", "paginate", "low", "search") else kind,
                 "depth": rst["depth"] + 1, "status": "pending", "reason": "", "needs": [], "retries": 0, "sd": 0,
                 "flow": None, "disabled": False, "hidden": False, "new_apis": 0, "result": None,
                 "token": f"route|{ut}", "created": now(), "route": True, "hidden_route": ut not in linked}
            d["actions"][aid] = a
            rst["actions"].append(aid)
            if a["kind"] == "terminal":
                a["status"] = "deferred_terminal"; d["terminal"].append(aid)
            elif a["kind"] in ("destructive", "bulk"):
                a["status"] = "deferred_late"; d["late"].append(aid)
            elif a["kind"] == "out_of_scope":
                a["status"] = "skipped"; a["reason"] = "out_of_scope"
            else:
                d["queue"].append(aid)
            new_routes += 1
    m["recon_rounds"] = m.get("recon_rounds", 0) + 1
    m["recon_scripts"] = data.get("scripts", 0)
    S.event("recon", scripts=data.get("scripts"), bytes=data.get("bytes"), goals_new=new_goals,
            routes_new=new_routes, goals=len(d.get("goals", {})))
    return new_goals, new_routes


def run_recon(out, session):
    rc, raw = pw(session, "eval", RECON_JS, timeout=180)
    mres = re.search(r"###\s*Result\s*\n(.*?)(?:\n###\s|\Z)", raw or "", re.S)
    try:
        data = json.loads((mres.group(1) if mres else raw).strip())
        if isinstance(data, str):
            data = json.loads(data)
    except Exception:
        return f"RECON failed: {' '.join((raw or '').split())[:200]}"
    save_new(os.path.join(out, "recon.json"), data)
    with Store(out).locked() as S:
        g, r = apply_recon(S, data)
        total = len(S.d.get("goals", {}))
    return (f"RECON scripts={data.get('scripts')} api_targets={total} (+{g}) routes_queued=+{r} "
            f"(targets guide the crawl; they count only when a UI action sends them)")


def script_count(session):
    rc, raw = pw(session, "eval", SCRIPT_COUNT_JS)
    m_ = re.search(r"###\s*Result\s*\n\s*(\d+)", raw or "")
    return int(m_.group(1)) if m_ else 0


def cmd_recon(args):
    with Store(args.out).locked(write=False) as S0:
        session = S0.m["session"]
    print(run_recon(os.path.abspath(args.out), session))


# ---- sessionStorage (apps keep basket ids, wizard state there; state-save does not) ----------
SS_DUMP_JS = "(() => { try { return JSON.stringify(Object.entries(sessionStorage)); } catch (e) { return '[]'; } })()"


def ss_path(state_file):
    return state_file + ".session.json"


def dump_session_storage(session, state_file):
    rc, out = pw(session, "eval", SS_DUMP_JS)
    items = extract_json_array(out or "")
    if not isinstance(items, list):
        return 0
    items = [x for x in items if isinstance(x, list) and len(x) == 2]
    path = ss_path(state_file)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(items, f)
    return len(items)


def restore_session_storage(session, state_file):
    path = ss_path(state_file)
    if not os.path.exists(path):
        return 0
    try:
        items = json.load(open(path))
    except Exception:
        return 0
    if not items:
        return 0
    js = ("(() => { const d = " + json.dumps(items) + "; let n = 0; for (const [k, v] of d) "
          "{ try { sessionStorage.setItem(k, v); n++; } catch (e) {} } return n; })()")
    pw(session, "eval", js)
    pw(session, "reload")
    return len(items)


def save_browser_state(session, state_file):
    pw(session, "state-save", state_file)
    return dump_session_storage(session, state_file)


# ---- form engine ---------------------------------------------------------------------------
FILE_BTN_RE = re.compile(r"\b(choose file|browse|upload|select (a )?file|attach|chọn tệp|tải lên|đính kèm)\b", re.I)
CAPTCHA_FIELD_RE = re.compile(r"captcha|what is|security check|mã xác nhận", re.I)
RESULT_FIELD_RE = re.compile(r"\b(result|kết quả)\b", re.I)


def is_captcha_field(name, raw):
    return bool(CAPTCHA_FIELD_RE.search(name or "") or
                (RESULT_FIELD_RE.search(name or "") and re.search(r"captcha", raw or "", re.I)))
EXPR_RE = re.compile(r"(?<![\w.])(\d{1,4}(?:\s*[-+*xX×/]\s*\d{1,4}){1,5})(?![\w.])")
ERROR_TEXT_RE = re.compile(r"\b(required|invalid|must|please (enter|provide|select)|error|not valid|too short|"
                           r"too long|bắt buộc|không hợp lệ|vui lòng)\b", re.I)
OTP_FIELD_RE = re.compile(r"\b(otp|one[- ]time|2fa|two[- ]factor|totp|authenticator|verification code|"
                          r"security token|mã xác thực|mã otp)\b", re.I)
PLACEHOLDER_OPT_RE = re.compile(r"^\s*$|^(-+|select|choose|please select|chọn|--.*--)\b", re.I)


def solve_captcha(raw):
    """Answer a plain arithmetic challenge shown on the page ("What is 9+6*4 ?").
    Looks right after a CAPTCHA / 'what is' label first; counters such as 0/160 are ignored."""
    spots = [mm.end() for mm in re.finditer(r"captcha|what is|how much is|solve|tính", raw, re.I)]
    windows = [raw[s:s + 400] for s in spots]
    for win in windows:
        for mm in EXPR_RE.finditer(win):
            expr = mm.group(1).replace("x", "*").replace("X", "*").replace("×", "*")
            if not re.fullmatch(r"[\d\s+\-*/]+", expr) or not re.search(r"[+\-*]", expr):
                continue                           # needs + - or *: "0/160" or "12/30" are not challenges
            try:
                val = eval(expr, {"__builtins__": {}}, {})     # digits and + - * / only (checked above)
            except Exception:
                continue
            if isinstance(val, float):
                val = int(val) if val.is_integer() else round(val, 2)
            return str(val)
    return None


def field_value(m, el, n, raw, variant=0):
    """A valid, ordinary value for a form field, from its accessible name."""
    run = re.sub(r"[^A-Za-z0-9-]", "", m["run_id"])[:24] or "run"
    nm = (el.get("name") or "").lower()
    role = el["role"]
    pwd = "Swtest#2026pw" + ("x" if variant else "")
    num = ["2", "1", "10", "100", "1000"][variant % 5]
    longtext = f"SWTEST-{run}-{n} automated test note" + (" with a longer description for validation" if variant >= 2 else "")
    rules = [
        (r"e-?mail|correo|thư điện tử", f"swtest{n}{'v' if variant else ''}.{run.lower()}@example.com"),
        (r"(confirm|repeat|retype|again|nhập lại).*(pass|mật)|(pass|mật).*(again|confirm|repeat|nhập lại)", pwd),
        (r"pass(word|wort)?\b|mật khẩu|\bpin\b", pwd),
        (r"card ?(number|no)|số thẻ", "4111111111111111"),
        (r"\b(cvv|cvc|security code)\b", "123"),
        (r"expir\w* ?month|\bmonth\b|tháng", "12"),
        (r"expir\w* ?year|\byear\b|năm", "2030"),
        (r"expir|mm ?/ ?yy", "12/30"),
        (r"phone|mobile|\btel\b|số điện thoại|\bsđt\b", "5551234567" if not variant else "0912345678"),
        (r"\bzip\b|postal|post ?code|mã bưu", "70000"),
        (r"quantity|\bqty\b|amount|số lượng|\bcount\b|number of|số tiền", num),
        (r"price|cost|giá", "10"),
        (r"\bage\b|tuổi", "30"),
        (r"\burl\b|website|homepage|\blink\b", "https://example.com/swtest"),
        (r"\bdate\b|ngày|birthday|\bdob\b", "2026-12-31" if not variant else "12/31/2026"),
        (r"\btime\b|giờ", "10:30"),
        (r"user ?name|\blogin\b|tên đăng nhập|handle|nickname", f"swtest_{run.lower()}_{n}"),
        (r"search|tìm", "apple"),
        (r"comment|message|review|feedback|description|\bnote|nội dung|mô tả|tin nhắn|\btext\b|complain",
         longtext),
    ]
    if is_captcha_field(nm, raw):
        if m.get("lab_captcha") == "allow":
            return solve_captcha(raw) or ""
        return None
    for rx, val in rules:
        if re.search(rx, nm, re.I):
            return val
    if role == "spinbutton":
        return num
    return f"SWTEST-{run}-{n}" + ("-longer-value" if variant >= 2 else "")


def native_options(raw, ref):
    """Option names listed under a native <select> (combobox) in the snapshot."""
    lines = raw.splitlines()
    for i, line in enumerate(lines):
        if f"[ref={ref}]" not in line:
            continue
        ind = len(line) - len(line.lstrip())
        opts = []
        for nxt in lines[i + 1:i + 120]:
            if not nxt.strip():
                continue
            if len(nxt) - len(nxt.lstrip()) <= ind:
                break
            om = re.search(r'-\s+option\s+"((?:[^"\\]|\\.)*)"(.*)$', nxt)
            if om:
                opts.append((om.group(1).replace('\\"', '"'), "[selected" in om.group(2)))
        return opts
    return []


def choose_option(S, session, el, raw, cur, variant=0):
    opts = native_options(raw, el["ref"])
    if opts:
        good = [o for o, sel in opts if not sel and not PLACEHOLDER_OPT_RE.match(o)]
        if good:
            pw(session, "select", el["ref"], good[min(variant, len(good) - 1)])
            return True
        return False
    rc, _ = pw(session, "click", el["ref"])
    if rc != 0:
        return False
    time.sleep(0.6)
    take_snapshot(session, cur)
    els = read_snapshot(cur)
    opts = [e for e in els if e["role"] == "option" and not e["disabled"] and not e["checked"]
            and not PLACEHOLDER_OPT_RE.match(e["name"] or "")]
    if not opts:
        pw(session, "press", "Escape")
        return False
    pick = opts[min(variant, len(opts) - 1)]
    pw(session, "click", pick["ref"])
    time.sleep(0.4)
    return True


def click_file_button(session, ref, label):
    """Click a file picker button and answer the chooser with a fitting test file."""
    png, pdf = upload_files()
    cmd = ["playwright-cli", f"-s={session}", *pw_argv(("click", ref), pw_env())]
    rc, out = _pw_raw(cmd, 60)
    if FILE_CHOOSER_RE.search(out or "") or "chooser" in (out or "").lower():
        f = pdf if re.search(r"pdf|document|zip|tài liệu|complain|invoice|resume|cv", label or "", re.I) else png
        _pw_raw(["playwright-cli", f"-s={session}", "upload", f], 60)
        return True
    return False


def fill_form(S, session, a, cur, variant=0, submit_name=None):
    """Fill every enabled field next to the action's control (same region: dialog or main).
    Returns (n_filled, notes)."""
    m = S.m if hasattr(S, "m") else S
    raw = open(cur, encoding="utf-8", errors="replace").read()
    els = read_snapshot(cur)
    target, _ = find_element(els, a) if a.get("role") not in ("goal",) else (None, [])
    region = target["region"] if target else "main"
    fields = [e for e in els if e["role"] in FIELD_ROLES and e["region"] == region and not e["disabled"]
              and e["ref"] and not (e["role"] == "searchbox" and a.get("kind") != "search")]
    if region == "main" and a.get("kind") != "search":
        fields = [e for e in fields if not SEARCH_RE.search(e["name"] or "")
                  and not (not e["name"] and e.get("box") and e["box"][1] < 72)]   # unnamed header search box
    n, notes, radio_done = 0, [], any(e["role"] == "radio" and e["checked"] for e in fields)
    seq = S.d["counters"].get("executed", 0) if hasattr(S, "d") else 0
    for e in fields:
        r = e["role"]
        if r in ("textbox", "searchbox", "spinbutton"):
            if e.get("value") and variant == 0:
                continue                      # pre-filled (edit form, defaults): keep
            val = field_value(m, e, seq * 10 + n, raw, variant)
            if val is None or (val == "" and is_captcha_field(e["name"], raw)):
                notes.append(f"captcha field '{e['name']}' left empty" +
                             (" (lab_captcha=deny)" if val is None else " (no arithmetic challenge found)"))
                continue
            rc, out = pw(session, "fill", e["ref"], val)
            if rc == 0:
                n += 1
        elif r == "combobox":
            if choose_option(S, session, e, raw, cur, variant):
                n += 1
                raw = open(cur, encoding="utf-8", errors="replace").read() if os.path.exists(cur) else raw
        elif r in ("checkbox", "switch"):
            if not e["checked"]:
                pw(session, "click", e["ref"])
                n += 1
        elif r == "radio":
            if not radio_done:
                pw(session, "click", e["ref"])
                radio_done = True
                n += 1
        elif r == "slider":
            pw(session, "click", e["ref"])          # a click sets a value (middle of the range)
            n += 1
    for e in els:
        if e["region"] == region and e["ref"] and e["role"] in ("button", "clickable") and FILE_BTN_RE.search(e["name"] or "") \
                and (e["name"] or "") != (submit_name or a.get("name")):
            if click_file_button(session, e["ref"], (e["name"] or "") + " " + (a.get("name") or "")):
                n += 1
                notes.append("file uploaded")
    return n, notes


# ---- engine -----------------------------------------------------------------------------------
FORM_KINDS = ("submit",)
CLICK_KINDS = ("nav", "click", "paginate", "low", "flow", "subgoal", "terminal", "destructive", "bulk",
               "modify", "toggle")
RESOURCE_HINTS = [
    ("basket_item", r"basket|cart|bag|giỏ"), ("address", r"address|địa chỉ"),
    ("payment_card", r"card|payment|thẻ"), ("order", r"order|checkout|đơn"),
    ("wishlist_item", r"wish|favou?rite|yêu thích"), ("review", r"review|rating|đánh giá"),
    ("file_upload", r"upload|file|tệp"), ("comment", r"comment|bình luận"), ("ticket", r"ticket|complain"),
]


def help_push(out, act, why):
    """Hand an action to the agent and let the engine continue with others."""
    with Store(out).locked() as S:
        d = S.d
        a = d["actions"].get(act)
        if not a:
            return "?"
        S.remove_everywhere(act)
        helps = d.setdefault("help", [])
        if len([x for x in helps if x in d["actions"]]) >= HELP_CAP:
            a["status"] = "failed"; a["reason"] = "needs_agent"
            S.log_issue(act, "needs_agent", why[:300] + " (HELP list full)")
            return "FAILED"
        a["status"] = "help"; a["help_why"] = why[:400]
        if act not in helps:
            helps.append(act)
        return "HELP"


def auto_produce(out, act, harvest_text):
    """A 2xx create/update call -> the matching resource exists now (wakes parked actions)."""
    made = []
    for mm in re.finditer(r"^\s*[+=]\s*(?:NEW\s+)?(POST|PUT|PATCH)\s+(\S+)\s+\[(\d{3})\]", harvest_text, re.M):
        meth, path, code = mm.group(1), mm.group(2), int(mm.group(3))
        if code >= 300 or AUTH_PATH_RE.search(path):
            continue
        res = next((r for r, rx in RESOURCE_HINTS if re.search(rx, path, re.I)), None) or noun_of(path)
        if res and res not in made:
            made.append(res)
    if not made:
        return []
    with Store(out).locked() as S:
        d = S.d
        for res in made:
            d["resources"][res] = d["resources"].get(res, 0) + 1
            lst = d["producers"].setdefault(res, [])
            src = d["actions"].get(act, {}).get("clone_of") or act
            if src not in lst:
                lst.insert(0, src)
            woke = wake(S, res)
            S.event("produce", resource=res, by=act, auto=True, woke=woke)
    return made


def mark_consumers(out, cur):
    """Our marker (SWTEST-<run>-n) shows up on this screen: it displays data a form created, so its
    remaining controls get a bonus (inter-state dependency, Black Widow)."""
    try:
        raw = open(cur, encoding="utf-8", errors="replace").read()
    except OSError:
        return
    with Store(out).locked(write=False) as S0:
        run = re.sub(r"[^A-Za-z0-9-]", "", S0.m["run_id"])[:24]
        at = S0.d.get("at")
        flagged = (S0.d["states"].get(at) or {}).get("consumer")
    if at and not flagged and f"SWTEST-{run}-".lower() in raw.lower():
        with Store(out).locked() as S:
            sid = S.d["states"][at].get("alias_of") or at
            S.d["states"][sid]["consumer"] = True
            S.event("consumer_state", state=sid)


def _ref_of(loc):
    mref = re.match(r"REF (\S+)(?: DISABLED)?(?: candidates=\d+)?$", (loc or "").splitlines()[0] if loc else "")
    return (mref.group(1), "DISABLED" in loc.splitlines()[0]) if mref else (None, False)


# kinds worth the agent's time when the engine fails; the others are retried once in the final pass
HELP_KINDS = ("submit", "flow", "subgoal", "modify", "destructive", "terminal", "goal")


def blocked(out, act, reason, why, res, label):
    """Human verification (OTP, image CAPTCHA): logged, never handed to the agent."""
    with Store(out).locked() as S:
        a = S.d["actions"][act]
        S.remove_everywhere(act)
        a["status"] = "failed"; a["reason"] = reason
        S.log_issue(act, reason, why)
    res["line"] = f"RUN {label} -> {reason} ({why[:100]})"
    return res


def recreate_then_retry(out, act):
    """An edit/delete (or icon) control of a row is gone: the row was deleted (an earlier delete, a
    reset, another role). Run again the form that created that kind of data on the same screen type,
    then retry this action. Once per action (v3.1.1). Returns the producer action id or None."""
    with Store(out).locked() as S:
        d = S.d
        b = d["actions"].get(act)
        if not b or b.get("recreated") or not (b.get("synthetic") or b["kind"] in ("modify", "destructive")):
            return None
        if S.m.get("recreates", 0) >= 12:
            return None
        st = d["states"].get(b["state"]) or {}
        tpl = st.get("url_tpl")
        prod = None
        # the data this control works on: "delete comment [icon]" -> producers of "comment(s)" first
        words = [w for w in ev_words(b.get("name", "")) if len(w) >= 3 and w not in HINT_GENERIC
                 and w not in NOUN_STOP]
        stem = lambda w: re.sub(r"(ies|es|s)$", "", w.lower())[:6]
        prods = sorted(d.get("producers", {}).items(),
                       key=lambda kv: 0 if any(stem(w) == stem(kv[0]) for w in words) else 1)
        for res_, lst in prods:
            for x in lst:
                p = d["actions"].get(x)
                if p and p["id"] != act and p.get("kind") in ("submit", "subgoal", "flow") \
                        and (d["states"].get(p["state"]) or {}).get("url_tpl") == tpl:
                    prod = p
                    break
            if prod:
                break
        if not prod:
            return None
        b["recreated"] = True
        b["status"] = "pending"
        S.remove_everywhere(act)
        cid = S.nid("A")
        clone = {k: v for k, v in prod.items() if k not in ("id", "status", "result", "new_apis", "retries")}
        clone.update({"id": cid, "kind": "subgoal", "status": "pending", "retries": 0, "clone_of": prod["id"],
                      "needs": [], "new_apis": 0, "result": None, "disabled": False, "followed": True,
                      "created": now(), "recreate_for": act})
        d["actions"][cid] = clone
        d["stack"].append(act)          # retried right after the clone
        d["stack"].append(cid)          # popped first
        S.m["recreates"] = S.m.get("recreates", 0) + 1
        S.event("recreate", action=act, producer=prod["id"], clone=cid)
        return prod["id"]


def defer_action(out, act, why, res, label, help_kind=False):
    with Store(out).locked() as S:
        a = S.d["actions"][act]
        S.remove_everywhere(act)
        if a.get("retries", 0) >= 1 and help_kind:
            pass
        elif a.get("retries", 0) >= 1:
            a["status"] = "failed"; a["reason"] = "inactive_unknown"
            S.log_issue(act, "inactive_unknown", why)
            res["line"] = f"RUN {label} -> failed ({why[:100]})"
        else:
            a["status"] = "inactive_unknown"; a["evidence"] = why[:400]; a["detail"] = why[:200]
            S.d["waiting"].append(act)
            res["line"] = f"RUN {label} -> deferred to the final pass ({why[:100]})"
            res["note"] = ""
            return res
    if help_kind and a.get("retries", 0) >= 1:
        r = help_push(out, act, why)
        res["help"] = why
        res["line"] = f"RUN {label} -> {r}: {why[:160]}"
        return res
    res["note"] = ""
    return res


def reopen_and_locate(out, session, nx, act, cur):
    """A click timed out (the control sits in a menu/panel that closed, or behind a backdrop):
    close what is open, replay the way to the screen, locate again."""
    pw(session, "press", "Escape")
    r = _captured(cmd_restore, argparse.Namespace(out=out, to=nx["state"], action=act))
    if not r.startswith("MATCH"):
        return None
    loc = _captured(cmd_locate, argparse.Namespace(out=out, action=act, snapshot=cur))
    ref, disabled = _ref_of(loc)
    return None if disabled else ref


CONFIRM_BTN_RE = re.compile(r"^\s*(ok|okay|yes|confirm|delete|remove|discard|xo[áa]|x[oó]a|đồng ý|có|ch[aắ]c ch[aắ]n|"
                            r"continue|proceed|submit|save|apply|accept|i understand|đã hiểu|tiếp tục|"
                            r"yes,? (delete|remove)|delete (it|permanently)|remove (it|permanently))\b", re.I)


def dialog_value(S0, msg):
    """The text typed into a prompt() dialog (an empty accept gives the app "")."""
    val = None
    try:
        val = field_value(S0.m, {"name": msg, "role": "textbox"}, S0.d["counters"].get("executed", 0) * 10, msg, 0)
    except Exception:
        val = None
    return str(val or f"SWTEST-{S0.m.get('run_id', 'run')} edited")[:200]


def settle_dialogs(out, session, act, a, kind, phase, S0, h, res, label, rounds=5):
    """Handle browser dialogs one after the other until none is open (a confirm followed by an
    alert "Deleted!", a prompt then a confirm...). Returns (harvest text, early result or None)."""
    for _ in range(rounds):
        if not (h.startswith("DIALOG_OPEN") or "\nDIALOG_OPEN" in h):
            break
        accept = kind in ("destructive", "bulk", "terminal", "modify") or phase in ("late", "terminal")
        dm = re.search(r'DIALOG_OPEN \[(\w+|\?)\] "(.*?)" a browser dialog', h, re.S)
        typ, msg = (dm.group(1), dm.group(2)) if dm else ("?", "")
        if msg and SYSTEM_KILL_RE.search(msg) and not S0.m.get("allow_system_reset") \
                and not (phase == "terminal" and a.get("system_kill")):
            pw(session, "dialog-dismiss")
            with Store(out).locked() as S:
                b = S.d["actions"][act]
                b["dialog"] = msg[:120]
                defer_wipe(S, b, f"its dialog resets/wipes the application: {msg[:80]}")
                b["result"] = None
            res["line"] = (f"RUN {label} -> its dialog wipes the application (\"{msg[:60]}\"): "
                           + ("skipped" if S0.m.get("block_system_reset") else "runs at the very end"))
            return h, res
        if msg and SYSTEM_KILL_RE.search(msg):
            accept = True                     # the wipe itself, at the end of the run
        if a.get("synthetic") and not accept and typ in ("confirm", "prompt"):
            # an icon whose function the DOM did not tell: the confirm text does ("Delete this file?")
            later = "terminal" if (ACCOUNT_KILL_RE.search(msg) or TERMINAL_RE.search(msg)) else \
                ("destructive" if DESTRUCTIVE_RE.search(msg) or BULK_RE.search(msg) else "")
            if later:
                pw(session, "dialog-dismiss")
                with Store(out).locked() as S:
                    b = S.d["actions"][act]
                    b["kind"], b["dialog"] = later, msg[:120]
                    b["hint"] = b.get("hint") or ("delete" if later == "destructive" else "terminal")
                    S.remove_everywhere(act)
                    if later == "terminal":
                        b["status"] = "deferred_terminal"; S.d["terminal"].append(act)
                    elif S.m["destructive"] in ("late", "free"):
                        b["status"] = "deferred_late"; S.d["late"].append(act)
                    else:
                        b["status"] = "skipped"; b["reason"] = "skipped_destructive"
                        S.log_issue(act, "skipped_destructive", f"confirm says: {msg[:80]}")
                    b["result"] = None
                res["line"] = f"RUN {label} -> its confirm says \"{msg[:60]}\": {later}, run later (dismissed now)"
                return h, res
            accept = True                     # a neutral confirmation ("Save?", "Continue?")
        if typ in ("alert", "beforeunload"):
            pw(session, "dialog-accept")      # an information box: just close it and go on
        elif typ == "prompt" and not DESTRUCTIVE_RE.search(msg):
            pw(session, "dialog-accept", dialog_value(S0, msg))
        else:
            pw(session, "dialog-accept" if accept else "dialog-dismiss")
        h = _captured(cmd_harvest, argparse.Namespace(out=out, action=act, settle=None, no_dom_scan=False))
    return h, None


def confirm_in_page(out, session, act, kind, phase, S0, h, res, label, rounds=2):
    """An in-page confirmation (a modal with "Delete" / "Yes" / "Confirm") opened by an edit/delete
    action is part of the same flow: confirm it right away instead of leaving it for later."""
    for _ in range(rounds):
        if re.search(r"^\s*[+=]\s*(?:NEW\s+)?(POST|PUT|PATCH|DELETE)\s", h, re.M):
            break                              # the write already happened
        mres = re.search(r"^RESULT (NEW|SAME|KNOWN|TEMPLATE) (S\d+)", h, re.M)
        if not mres:
            break
        with Store(out).locked(write=False) as Sx:
            d = Sx.d
            sid = d["states"][mres.group(2)].get("alias_of") or mres.group(2)
            cand = [d["actions"][x] for x in d["states"][sid]["actions"]]
        confirm = [c for c in cand if c["status"] in ("pending", "deferred_late")
                   and not CLOSE_RE.match(c.get("name") or "")
                   and (phase == "terminal" or not SYSTEM_KILL_RE.search(c.get("name") or ""))
                   and ((c["region"] == "dialog" and c["role"] in ("button", "clickable", "menuitem")
                         and CONFIRM_BTN_RE.search(c.get("name") or ""))
                        # a row menu ("...") opened by the delete control: its own Delete item
                        or (c["role"] == "menuitem" and kind in ("destructive", "bulk")
                            and DESTRUCTIVE_RE.search(c.get("name") or "")))]
        if not confirm:
            break
        c = sorted(confirm, key=lambda x: (0 if DESTRUCTIVE_RE.search(x["name"]) else 1, -x.get("pos", 0)))[0]
        cur = os.path.join(out, "snaps", "current.yaml")
        take_snapshot(session, cur)
        loc = _captured(cmd_locate, argparse.Namespace(out=out, action=c["id"], snapshot=cur))
        ref, disabled = _ref_of(loc)
        if not ref or disabled:
            break
        with Store(out).locked() as S:
            b = S.d["actions"][c["id"]]
            S.remove_everywhere(c["id"])
            b["status"] = "running"
            # the rest of that modal (Cancel, x) is handled: it closes with the confirmation
            for x in S.d["states"][sid]["actions"]:
                y = S.d["actions"][x]
                if y["id"] != c["id"] and y["region"] == "dialog" and y["status"] in ("pending", "deferred_late"):
                    S.remove_everywhere(x)
                    y["status"], y["reason"] = "dup", c["id"]
        pw(session, "click", ref)
        h2 = _captured(cmd_harvest, argparse.Namespace(out=out, action=c["id"], settle=None, no_dom_scan=False))
        h2, _ = settle_dialogs(out, session, c["id"], dict(c), "destructive" if kind in ("destructive", "bulk")
                               else kind, phase, S0, h2, {"line": ""}, label)
        h = h + "\n" + h2
        res["note"] = (res.get("note", "") + f" confirmed in page with {c['id']} \"{c['name'][:30]}\"").strip()
    return h


REVEAL_JS = """row => {
  const want = %s, nth = %d;
  const t = v => (v || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  const names = x => [x.getAttribute('aria-label'), x.getAttribute('title'), x.textContent].map(t);
  const all = [...row.querySelectorAll('button, a, [role=button], [role=menuitem], [onclick]')]
    .filter(x => names(x).includes(want));
  const c = all[Math.min(nth, all.length - 1)];
  if (!c) return 'none';
  c.dispatchEvent(new MouseEvent('mouseover', {bubbles: true}));
  c.click();
  return 'clicked';
}"""


def reveal_and_locate(out, session, act, a, cur, loc, settle):
    """A control drawn only while its row is hovered (zero-size box, no ref): hover the row and
    locate it again; if it still has no ref, click it from the DOM inside that row (v3.1.4).
    Returns (ref, disabled, js_clicked)."""
    row = loc.split()[1]
    pw(session, "hover", row)
    time.sleep(max(0.6, settle * 0.5))
    take_snapshot(session, cur)
    loc2 = _captured(cmd_locate, argparse.Namespace(out=out, action=act, snapshot=cur))
    ref, disabled = _ref_of(loc2)
    if ref:
        return ref, disabled, False
    if not loc2.startswith("REVEAL"):
        return None, False, False
    row = loc2.split()[1]                  # the row was chosen by the action's nth already
    want = " ".join((a["name"] or "").split()).lower()
    rc, o = pw(session, "eval", REVEAL_JS % (json.dumps(want), 0), row)
    return None, False, rc == 0 and "clicked" in (o or "")


def engine_step(out, nx):
    """Execute one action handed out by `next`. Returns dict(line, new, stop, help)."""
    act, kind = nx["action"], nx.get("kind")
    with Store(out).locked(write=False) as S0:
        a = dict(S0.d["actions"][act])
        session, settle, phase = S0.m["session"], S0.m["settle"], S0.m["phase"]
        orig_kind = (S0.d["actions"].get(a.get("clone_of") or "") or {}).get("kind")
    cur = os.path.join(out, "snaps", "current.yaml")
    label = f"{act} {kind} {a['role']} \"{(a.get('name') or '')[:48]}\""
    res = {"line": "", "new": [], "stop": None, "help": None, "note": ""}

    def to_help(why):
        r = help_push(out, act, why)
        res["help"] = why
        res["line"] = f"RUN {label} -> {r}: {why[:160]}"
        return res

    if kind == "goal":
        return to_help(a.get("help_why") or "goal task")
    login_link = a["role"] == "link" and a.get("url") and S0.m.get("login_url_re") and \
        re.search(S0.m["login_url_re"], str(a["url"]), re.I)
    if login_link or (kind in ("submit", "flow", "subgoal", "click") and LOGIN_SUBMIT_RE.search(a.get("name") or "")
                      and not SIGNUP_RE.search(a.get("name") or "") and a["role"] != "link"):
        # a login form while logged in: submitting it with made-up data could switch the browser to
        # another account. The run logs in only with ACCOUNT (the login API is already recorded).
        with Store(out).locked() as S:
            b = S.d["actions"][act]
            b["status"] = "skipped"; b["reason"] = "login_form_skipped"
            S.log_issue(act, "login_form_skipped", "login form during the crawl: never submitted with other data")
        res["line"] = f"RUN {label} -> skipped (login form)"
        return res
    if kind == "terminal" and PASSWORD_RE.search(a.get("name") or ""):
        return to_help("password change needs the real password: open it, enter the CURRENT password and the "
                       "SAME password as the new one (the account stays usable); if the app refuses an unchanged "
                       f"password: `CS fail {act} --reason terminal_not_allowed`")
    if "RELOGIN_FIRST" in (nx.get("flags") or []):
        r = _captured(cmd_relogin, argparse.Namespace(out=out))
        if not r.startswith("RESTORED") and "RESTORED" not in r:
            help_push(out, act, "session could not be restored from auth.json")
            res["stop"] = ("RUN STOPPED NEED_LOGIN: log in through the UI with ACCOUNT, `CS pw -- state-save "
                           f"{os.path.join(out, 'auth.json')}`, `CS session --event restored`, then `CS run` again.")
            return res
    how = ""
    js_clicked = False
    # 1) navigate (a route read from the client code has no control on any screen: always open it)
    if nx.get("direct") and (a.get("route") or not nx.get("at_ok")):
        pw(session, "goto", nx["direct"])
        time.sleep(settle)
        dismiss_overlays(session, settle)
        how = "direct"
    else:
        if not nx.get("at_ok"):
            r = _captured(cmd_restore, argparse.Namespace(out=out, to=nx["state"], action=act))
            if r.startswith("SESSION_LOST"):
                # only a lost session justifies a relogin (a drifted screen does not: it costs ~10 s)
                _captured(cmd_relogin, argparse.Namespace(out=out))
                r = _captured(cmd_restore, argparse.Namespace(out=out, to=nx["state"], action=act))
                if r.startswith("SESSION_LOST") and a.get("system_kill"):
                    # a plain server page (/resetData.php) shows none of the app's login marks: the
                    # restore did reach it after a fresh login, so go on (v3.1.4)
                    r = "MATCH page without the login marker"
            if not r.startswith("MATCH"):
                if a.get("retries", 0) < 1:
                    with Store(out).locked() as S:
                        b = S.d["actions"][act]
                        b["retries"] += 1; b["status"] = "pending"
                        S.remove_everywhere(act)
                        S.d["queue"].append(act)      # try again later from a different starting point
                    res["line"] = f"RUN {label} -> requeued (restore: {' '.join(r.split())[:100]})"
                    return res
                return to_help("restore failed: " + " ".join(r.split())[:200])
        elif not (os.path.exists(cur) and time.time() - os.path.getmtime(cur) < 8):
            take_snapshot(session, cur)       # the last harvest's snapshot is still fresh otherwise
        loc = _captured(cmd_locate, argparse.Namespace(out=out, action=act, snapshot=cur))
        ref, disabled = _ref_of(loc)
        if not ref and not loc.startswith("REVEAL"):
            take_snapshot(session, cur)
            loc = _captured(cmd_locate, argparse.Namespace(out=out, action=act, snapshot=cur))
            ref, disabled = _ref_of(loc)
        if not ref and loc.startswith("REVEAL"):
            ref, disabled, js_clicked = reveal_and_locate(out, session, act, a, cur, loc, settle)
        if not ref and not js_clicked:
            # hidden in a long page / lazy list: scroll, look again
            pw(session, "eval", "window.scrollTo(0, document.body.scrollHeight)")
            time.sleep(0.8)
            take_snapshot(session, cur)
            loc = _captured(cmd_locate, argparse.Namespace(out=out, action=act, snapshot=cur))
            ref, disabled = _ref_of(loc)
        if not ref and not js_clicked:
            prod = recreate_then_retry(out, act)
            if prod:
                res["line"] = f"RUN {label} -> control gone (row deleted?): re-create data with {prod}, then retry"
                return res
            if kind not in HELP_KINDS:
                return defer_action(out, act, "control not found: " + " ".join(loc.split())[:160], res, label)
            return to_help("control not found on the screen: " + " ".join(loc.split())[:200])
        is_form = kind in FORM_KINDS or (kind in ("subgoal", "modify") and orig_kind == "submit")
        if not is_form and kind in ("modify", "subgoal", "flow") and disabled:
            is_form = True                     # e.g. 'Continue' enabled only once a radio/field is set
        if js_clicked:
            how = "click (row control shown on hover: DOM click)"
        elif kind == "search":
            pw(session, "fill", ref, field_value(S0.m, {"name": "search", "role": "searchbox"}, 0, ""))
            pw(session, "press", "Enter")
            how = "search"
        elif kind == "select":
            raw = open(cur, encoding="utf-8", errors="replace").read()
            el = next((e for e in read_snapshot(cur) if e["ref"] == ref), None)
            ok = el and choose_option(S0, session, el, raw, cur)
            how = "select" if ok else "select-none"
        elif is_form:
            raw0 = open(cur, encoding="utf-8", errors="replace").read()
            otp = [e for e in read_snapshot(cur) if e["role"] in ("textbox", "spinbutton")
                   and OTP_FIELD_RE.search(e["name"] or "")]
            if otp:
                return blocked(out, act, "blocked_mfa", f"one-time code field '{otp[0]['name'][:60]}'", res, label)
            with Store(out).locked(write=False) as S1:
                n, notes = fill_form(S1, session, a, cur)
            take_snapshot(session, cur)
            loc = _captured(cmd_locate, argparse.Namespace(out=out, action=act, snapshot=cur))
            ref, disabled = _ref_of(loc)
            if ref and disabled and any("captcha" in x for x in notes):
                return blocked(out, act, "blocked_captcha", "; ".join(notes)[:200], res, label)
            for v in (1, 2, 3):                 # other values: number ranges, longer texts...
                if not (ref and disabled):
                    break
                with Store(out).locked(write=False) as S1:
                    fill_form(S1, session, a, cur, variant=v)
                take_snapshot(session, cur)
                loc = _captured(cmd_locate, argparse.Namespace(out=out, action=act, snapshot=cur))
                ref, disabled = _ref_of(loc)
            if not ref:
                return to_help("form control vanished after filling: " + " ".join(loc.split())[:160])
            if disabled:
                return to_help(f"stays DISABLED after filling {n} field(s): data missing (empty list/basket?) "
                               f"or a field the engine cannot fill" + (f"; {'; '.join(notes)}" if notes else ""))
            how = f"form {n} field(s)" + (f", {'; '.join(notes)}" if notes else "")
            rc, out_ = pw(session, "click", ref)
            if rc != 0 and INTERCEPT_RE.search(out_ or "") and dismiss_overlays(session, settle, force=True):
                rc, out_ = pw(session, "click", ref)
            if rc != 0:
                return defer_action(out, act, "click failed: " + " ".join((out_ or "").split())[:160], res, label,
                                    help_kind=True)
        else:
            if disabled:
                if kind not in HELP_KINDS:
                    return defer_action(out, act, "disabled when tried", res, label)
                return to_help("control is DISABLED (data missing or a choice to make first)")
            rc, out_ = pw(session, "click", ref)
            if rc != 0 and INTERCEPT_RE.search(out_ or "") and dismiss_overlays(session, settle, force=True):
                rc, out_ = pw(session, "click", ref)
            if rc != 0:
                ref = reopen_and_locate(out, session, nx, act, cur)
                if ref:
                    rc, out_ = pw(session, "click", ref)
            if rc != 0:
                return defer_action(out, act, "click failed: " + " ".join((out_ or "").split())[:160], res, label,
                                    help_kind=kind in HELP_KINDS and kind not in ("modify", "destructive"))
            how = "click"
    # 2) harvest (+ dialogs, in-page confirmations, session)
    h = _captured(cmd_harvest, argparse.Namespace(out=out, action=act, settle=None, no_dom_scan=False))
    h, early = settle_dialogs(out, session, act, a, kind, phase, S0, h, res, label)
    if early:
        return early
    if kind in ("destructive", "bulk", "modify", "terminal") or phase in ("late", "terminal"):
        h = confirm_in_page(out, session, act, kind, phase, S0, h, res, label)
    if kind in ("destructive", "bulk") and not re.search(r"^\s*[+=]\s*(?:NEW\s+)?(POST|PUT|PATCH|DELETE)\s", h, re.M):
        # clicked (and confirmed) but nothing was deleted: the control may need a real DOM click
        # (an overlay, a handler on the element itself), or a second confirmation
        take_snapshot(session, cur)
        loc2 = _captured(cmd_locate, argparse.Namespace(out=out, action=act, snapshot=cur))
        ref2, _ = _ref_of(loc2)
        if ref2:
            pw(session, "eval", "el => { el.scrollIntoView({block: 'center'}); el.click(); return 'clicked'; }", ref2)
            h2 = _captured(cmd_harvest, argparse.Namespace(out=out, action=act, settle=None, no_dom_scan=False))
            h2, early = settle_dialogs(out, session, act, a, kind, phase, S0, h2, res, label)
            if early:
                return early
            h2 = confirm_in_page(out, session, act, kind, phase, S0, h2, res, label)
            h = h + "\n" + h2
            how += " +dom-click"
    wrote = re.search(r"^\s*[+=]\s*(?:NEW\s+)?(POST|PUT|PATCH|DELETE)\s", h, re.M)
    stayed = bool(re.search(r"^RESULT SAME", h, re.M))
    if how.startswith("form") and not wrote and stayed:
        # nothing was written: a validation message? one more round with other values
        if ERROR_TEXT_RE.search(open(cur, encoding="utf-8", errors="replace").read()):
            with Store(out).locked(write=False) as S1:
                fill_form(S1, session, a, cur, variant=1)
            take_snapshot(session, cur)
            loc = _captured(cmd_locate, argparse.Namespace(out=out, action=act, snapshot=cur))
            ref, disabled = _ref_of(loc)
            if ref and not disabled:
                pw(session, "click", ref)
                h = _captured(cmd_harvest, argparse.Namespace(out=out, action=act, settle=None, no_dom_scan=False))
            if not re.search(r"^\s*[+=]\s*(?:NEW\s+)?(POST|PUT|PATCH|DELETE)\s", h, re.M):
                return to_help("form sent no write call after two attempts (validation message on screen)")
    new = [l.strip()[6:] for l in h.splitlines() if l.strip().startswith("+ NEW")]
    res["new"] = new
    made = auto_produce(out, act, h)
    mark_consumers(out, cur)
    rline = next((l for l in h.splitlines() if l.startswith("RESULT")), "RESULT ?")
    res["line"] = (f"RUN {label} ({how}) -> {rline[7:].split(' url=')[0]}" +
                   (f" | + {'; '.join(new)}" if new else "") + (f" | produced {','.join(made)}" if made else ""))
    if (a.get("system_kill") or kind == "system_kill") and wrote:
        with Store(out).locked() as S:
            # after a wipe nothing goes back to the crawl: the data it would work on is gone
            S.m["late_reloop"] = True
            S.m["wiped"] = True
    if re.search(r"^SESSION LOST", h, re.M) and (a.get("system_kill") or kind == "system_kill") and wrote:
        # the wipe removed the session (and maybe the account): the run is over, do not log in again
        with Store(out).locked() as S:
            S.m["logged_out"] = True
            S.m["logged_out_ts"] = now()
            for x in list(S.d["terminal"]):
                b = S.d["actions"][x]
                if b["status"] == "deferred_terminal" and not b.get("system_kill"):
                    b["status"], b["reason"] = "dup", f"session ended by the wipe {act}"
            S.event("session_ended_by_wipe", action=act)
        res["note"] = "the wipe ended the session (expected at the end of the run)"
        return res
    if re.search(r"^SESSION LOST", h, re.M):
        _captured(cmd_session, argparse.Namespace(out=out, event="lost", action=act))
        r = _captured(cmd_relogin, argparse.Namespace(out=out))
        if "RESTORED" not in r:
            res["stop"] = ("RUN STOPPED NEED_LOGIN: the session was lost and auth.json no longer works. Log in "
                           f"through the UI with ACCOUNT, `CS pw -- state-save {os.path.join(out, 'auth.json')}`, "
                           "`CS session --event restored`, then `CS run` again.")
        else:
            res["note"] = "session lost -> restored"
    if re.search(r"^SESSION ENDED", h, re.M):
        res["note"] = "final logout"
    if re.search(r"^ERROR", h, re.M):
        res["note"] = " ".join(h.split())[:200]
    return res


def cmd_run(args):
    """The v3 engine: runs actions until the time/action budget, DONE, or work only the agent can do."""
    out = os.path.abspath(args.out)
    t0 = time.time()
    deadline = t0 + args.seconds
    with Store(out).locked(write=False) as S0:
        session = S0.m["session"]
        rounds = S0.m.get("recon_rounds", 0)
        apis0 = len(S0.d["apis"])
    if not args.no_recon and rounds == 0:
        print(run_recon(out, session))
    scripts_seen = script_count(session) if not args.no_recon else 0
    done, quiet, helps, stopped = 0, 0, 0, None
    while time.time() < deadline and done < args.max:
        line = _captured(cmd_next, argparse.Namespace(out=out, at=None))
        try:
            nx = json.loads(line.splitlines()[-1])
        except (ValueError, IndexError):
            print(f"NEXT {line}")
            stopped = "next failed"
            break
        if nx.get("cmd") == "HELP":
            stopped = (f"RUN HELP {nx.get('pending')} action(s) need you before the terminal phase: run `CS help` "
                       f"and handle each one (it prints the same lines as `CS step`), until `NO_HELP`; then `CS run`.")
            break
        if nx.get("cmd") != "ACT":
            stopped = "RUN DONE: next is DONE. Run `CS report`."
            break
        try:
            r = engine_step(out, nx)
        except SystemExit:
            raise
        except Exception as e:                      # never let one odd page end the whole slice
            import traceback
            with open(os.path.join(out, "tmp", "engine_errors.log"), "a") as fe:
                fe.write(f"{now()} {nx.get('action')}\n{traceback.format_exc()}\n")
            help_push(out, nx["action"], f"engine error: {type(e).__name__}: {str(e)[:160]}")
            r = {"line": f"RUN {nx['action']} -> HELP (engine error {type(e).__name__})", "new": [], "help": 1}
        done += 1
        if r.get("help"):
            helps += 1
        if args.verbose or r.get("new") or r.get("note") or r.get("help"):
            print(r["line"] + (f" [{r['note']}]" if r.get("note") else ""))
            quiet = 0
        else:
            quiet += 1
        if r.get("stop"):
            stopped = r["stop"]
            break
        if not args.no_recon and done % 25 == 0:
            n_ = script_count(session)
            if n_ > scripts_seen:             # lazy-loaded bundles: more targets and routes
                scripts_seen = n_
                print(run_recon(out, session))
    with Store(out).locked(write=False) as S1:
        d = S1.d
        pend = [x for x in d.get("help", []) if x in d["actions"] and d["actions"][x]["status"] == "help"]
        miss = missing_goals(d)
        line = (f"RUN SUMMARY actions={done} new_apis={len(d['apis']) - apis0} apis={len(d['apis'])} "
                f"help_pending={len(pend)} targets_missing={len(miss)}/{len(d.get('goals', {}))} "
                f"phase={S1.m['phase']} elapsed={int(time.time() - t0)}s")
    print(line)
    if os.environ.get("CRAWL_PROFILE"):
        top = sorted(PW_STATS.items(), key=lambda kv: -kv[1][1])[:8]
        print("PROFILE " + " ".join(f"{k}={v[0]}x/{v[1]:.0f}s" for k, v in top))
    if stopped:
        print(stopped)
    elif done >= args.max or time.time() >= deadline:
        print("RUN PAUSED (budget of this call): run `CS run` again." +
              (" HELP items are waiting too: you may handle them now with `CS help`." if pend else ""))


def cmd_help(args):
    """Give the agent one action the engine could not do (or list / waive them)."""
    out = os.path.abspath(args.out)
    with Store(out).locked() as S:
        d = S.d
        helps = [x for x in d.get("help", []) if x in d["actions"] and d["actions"][x]["status"] == "help"]
        d["help"] = helps
        if args.list:
            for x in helps:
                a = d["actions"][x]
                print(f"{x}\t{a['kind']}\t{a['role']} \"{(a['name'] or '')[:50]}\"\t{a.get('help_why', '')[:160]}")
            print(f"HELP pending={len(helps)}")
            return
        if args.waive:
            for x in helps:
                a = d["actions"][x]
                a["status"] = "failed"; a["reason"] = "goal_not_reached" if a["kind"] == "goal" else "needs_agent"
                S.log_issue(x, a["reason"], "waived: " + a.get("help_why", "")[:300])
            d["help"] = []
            print(f"OK waived {len(helps)} HELP item(s); `CS run` continues to the end")
            return
        if not helps:
            print("NO_HELP nothing is waiting. Run `CS run`.")
            return
        act = helps.pop(0)
        d["help"] = helps
        a = d["actions"][act]
        why = a.get("help_why", "")
        if a["kind"] == "goal":
            a["status"] = "running"
            sid, url = a["state"], d["states"][a["state"]]["url"]
            goal = d["goals"].get(a.get("goal") or "", {})
        else:
            a["status"] = "pending"
            S.remove_everywhere(act)
            d["stack"].append(act)
            goal = None
    print(f"HELP {act} ({len(helps)} more after this) why: {why}")
    if goal is not None:
        r = _captured(cmd_restore, argparse.Namespace(out=out, to=sid, action=None))
        print(f"RESTORE {r}")
        print(f"GOAL {act}: make the application send {goal.get('method')} {goal.get('path')} through its UI "
              f"(start around {url}; the target came from the client-side code). Use `CS pw -- ...` to open "
              f"menus, pages, forms and fill them; then `CS harvest --action {act}` (it records everything the UI "
              f"sent). If no UI feature sends it: `CS fail {act} --reason goal_not_reached --detail \"<why>\"`. "
              f"Then `CS help` again.")
        return
    cmd_step(argparse.Namespace(out=out))
    print(f"Execute it (SKILL.md section 4), close it with one verdict (`CS harvest --action {act}` / `fail` / "
          f"`need` / ...), then `CS help` again.")


def cmd_release(args):
    """The worker is ending (budget, wrap-up): the next worker may take the ledger over at once."""
    with Store(args.out).locked() as S:
        S.m["session_ts"] = 0
        for x, b in S.d["actions"].items():
            if b["status"] == "running" and b["kind"] != "goal":
                b["status"] = "pending"
                S.remove_everywhere(x)
                S.d["stack"].append(x)
    print("OK released: another worker can continue this ledger now")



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
    s.add_argument("--strategy", default="coverage", choices=["coverage", "bfs_dfs", "bfs", "dfs", "best_first"],
                   help="coverage (v3 default): scored pick (novelty, learned gain, API targets, random share); "
                        "flows still run depth-first")
    s.add_argument("--destructive", default="late", choices=["late", "skip", "inline", "free"])
    s.add_argument("--allow-password-change", action="store_true")
    s.add_argument("--block-system-reset", action="store_true",
                   help="skip whole-application wipes (default: they run at the very end, before the logout)")
    s.add_argument("--keep-account", action="store_true",
                   help="free mode: do not run account deletion (default in free mode: the very last action)")
    s.add_argument("--allow-system-reset", action="store_true",
                   help="run whole-application wipes where they are met (default: deferred to the very end)")
    s.add_argument("--allow-account-delete", action="store_true",
                   help="free mode: run 'delete account' as the very last action (after logout + relogin)")
    s.add_argument("--lab-captcha", default="deny", choices=["deny", "allow"],
                   help="allow: the engine answers plain arithmetic CAPTCHAs (deliberately vulnerable labs)")
    s.add_argument("--epsilon", type=float, default=0.15, help="share of random picks (coverage strategy)")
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

    s = sp.add_parser("run", help="v3 engine: execute actions (clicks, forms, selects, dialogs) until the time "
                                  "budget, DONE, or work only the agent can do (HELP)")
    s.add_argument("--seconds", type=int, default=270, help="time budget of this call")
    s.add_argument("--max", type=int, default=400, help="action budget of this call")
    s.add_argument("--no-recon", action="store_true", help="do not read API targets/routes from the client JS")
    s.add_argument("--verbose", action="store_true", help="one line per action (default: only actions with news)")
    s.set_defaults(fn=cmd_run)

    s = sp.add_parser("help", help="one action the engine handed to the agent (same output as `step`)")
    s.add_argument("--list", action="store_true"); s.add_argument("--waive", action="store_true",
                                                                  help="give up all pending HELP items (logged)")
    s.set_defaults(fn=cmd_help)

    s = sp.add_parser("recon", help="read API targets and SPA routes from the client-side JavaScript")
    s.set_defaults(fn=cmd_recon)

    s = sp.add_parser("release", help="the worker ends: let the next worker take the ledger over at once")
    s.set_defaults(fn=cmd_release)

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
