"""Extract API calls (method + path) from JavaScript bundles, including minified ones.

The plain regex scanner only sees quoted "/api/..." literals and has to guess GET. Real SPAs build URLs:

    host = this.hostServer + "/api/Feedbacks"            // Angular service field
    find(a) { return this.http.get(this.host + "/", ...) }
    del(a)  { return this.http.delete(`${this.host}/${a}`) }
    let r = this.host + "/submitKey"; return this.http.post(r, n)
    fetch(`${API}/orders/${id}`, {method: "PUT"})

This module reads the *call sites* (`.get/.post/.put/.patch/.delete(`, `fetch(`, `axios(...)`, `$.ajax({url, type})`),
parses the first argument as a string expression (literals, template literals, identifiers joined with `+`) and
resolves identifiers to the nearest preceding assignment of the same name. What stays unresolved becomes either the
base URL (when it leads the expression) or a `{id}` parameter. No JS engine, no AST library: a small scanner that
is tolerant to minified code and fast on multi-MB bundles.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Union

Part = Union[Tuple[str, str], Tuple[str, list]]  # ("lit", text) | ("id", dotted.name) | ("tpl", [parts])

_IDENT_START = re.compile(r"[A-Za-z_$]")
_IDENT_CHAIN = re.compile(r"[A-Za-z_$][\w$]*(?:\??\.[A-Za-z_$][\w$]*)*")
_CALL_RE = re.compile(
    r"""(?:\.(?P<m>get|post|put|patch|delete|head)\s*\(\s*)"""       # http.get( / axios.post( / $http.put(
    r"""|(?:\b(?P<fetch>fetch|axios|ky|ofetch|\$fetch)\s*\(\s*)"""   # fetch(url, {method}) / axios(url)
    r"""|(?:\.(?P<req>request)\s*\(\s*["'`](?P<rm>GET|POST|PUT|PATCH|DELETE)["'`]\s*,\s*)""",  # HttpClient.request("PUT", url)
)
_AJAX_RE = re.compile(r"""\$\.ajax\s*\(\s*\{""")
_ASSIGN_RE = re.compile(r"""(?:(?<=[\s,;{(])|^)(?:this\.)?(?P<name>[A-Za-z_$][\w$]*)\s*(?<![=!<>])(?P<op>=|:)(?![=>])\s*""")
_METHOD_OPT_RE = re.compile(r"""\bmethod\s*:\s*["'`](GET|POST|PUT|PATCH|DELETE|HEAD)["'`]""", re.IGNORECASE)
_AJAX_URL_RE = re.compile(r"""\burl\s*:\s*""")
_AJAX_TYPE_RE = re.compile(r"""\b(?:type|method)\s*:\s*["'](GET|POST|PUT|PATCH|DELETE)["']""", re.IGNORECASE)
_STATIC_EXT_RE = re.compile(r"\.(png|jpe?g|gif|svg|ico|webp|css|woff2?|ttf|eot|map|mp4|mp3|html?|js|mjs|json\.map)$",
                            re.IGNORECASE)
_STATIC_DIR_RE = re.compile(r"^/(assets|static|images?|img|fonts?|css|i18n|locales?)(/|$)", re.IGNORECASE)
_HOLE = "\x00"


@dataclass(frozen=True)
class ApiCall:
    method: str
    path: str          # normalised path, parameters as {id}, no query string
    absolute_origin: str = ""   # "https://api.example.com" when the URL was absolute
    evidence: str = ""          # short snippet of the call site


# ------------------------------------------------------------------ expression scanner

def _read_string(text: str, i: int) -> Tuple[Optional[str], int]:
    q = text[i]
    j = i + 1
    out = []
    while j < len(text):
        c = text[j]
        if c == "\\":
            out.append(text[j + 1:j + 2])
            j += 2
            continue
        if c == q:
            return "".join(out), j + 1
        if c == "\n" and q != "`":
            return None, j
        out.append(c)
        j += 1
    return None, j


def _read_template(text: str, i: int, depth: int) -> Tuple[Optional[list], int]:
    """`...${expr}...` -> list of parts."""
    j = i + 1
    parts: list = []
    buf: List[str] = []
    while j < len(text):
        c = text[j]
        if c == "\\":
            buf.append(text[j + 1:j + 2])
            j += 2
            continue
        if c == "`":
            if buf:
                parts.append(("lit", "".join(buf)))
            return parts, j + 1
        if c == "$" and text[j + 1:j + 2] == "{":
            if buf:
                parts.append(("lit", "".join(buf)))
                buf = []
            inner, k = parse_expr(text, j + 2, depth + 1, stop="}")
            parts.append(("tpl", inner) if inner else ("id", "?"))
            # skip to the matching close brace
            level, k = 1, j + 2
            while k < len(text) and level:
                if text[k] == "{":
                    level += 1
                elif text[k] == "}":
                    level -= 1
                elif text[k] in "'\"`":
                    _s, k = (_read_template(text, k, depth + 1) if text[k] == "`" else _read_string(text, k))
                    continue
                k += 1
            j = k
            continue
        buf.append(c)
        j += 1
    return None, j


def parse_expr(text: str, i: int, depth: int = 0, stop: str = ",)") -> Tuple[list, int]:
    """Parse `a + "x" + `t${b}` + c.d` starting at i. Returns (parts, end). Stops at anything else."""
    parts: list = []
    n = len(text)
    expect_operand = True
    while i < n and depth < 6:
        c = text[i]
        if c in " \t\r\n":
            i += 1
            continue
        if expect_operand:
            if c in "'\"":
                s, i = _read_string(text, i)
                if s is None:
                    break
                parts.append(("lit", s))
            elif c == "`":
                tpl, i = _read_template(text, i, depth)
                if tpl is None:
                    break
                parts.extend(tpl if all(p[0] != "tpl" for p in tpl) else [("tpl", tpl)])
            elif _IDENT_START.match(c):
                m = _IDENT_CHAIN.match(text, i)
                assert m
                name = m.group(0).replace("?.", ".")
                i = m.end()
                # a call / index (`foo(x)`, `a[0]`) is not a plain value: treat as unknown
                if i < n and text[i] in "([":
                    parts.append(("id", "?"))
                    break
                parts.append(("id", name))
            else:
                break
            expect_operand = False
        else:
            if c == "+":
                i += 1
                expect_operand = True
                continue
            break
    return parts, i


# ------------------------------------------------------------------ resolution

def _has_url_literal(parts: list) -> bool:
    for kind, val in parts:
        if kind == "lit" and ("/" in val or val.startswith(("http", "."))):
            return True
        if kind == "tpl" and _has_url_literal(val):
            return True
    return False


class _Symbols:
    """name -> sorted positions + parsed right-hand sides of `name = expr` / `name: expr`."""

    def __init__(self, text: str) -> None:
        self.pos: Dict[str, List[int]] = {}
        self.rhs: Dict[str, List[list]] = {}
        for m in _ASSIGN_RE.finditer(text):
            name = m.group("name")
            start = m.end()
            if start >= len(text) or text[start] not in "'\"`" and not _IDENT_START.match(text[start]):
                continue
            parts, end = parse_expr(text, start, stop=",;)}")
            # `t = e && x ? a : b` is not a plain string expression: only keep complete right-hand sides
            tail = text[end:end + 1]
            if tail and tail not in ",;)}\n\r" :
                continue
            if not parts or not (_has_url_literal(parts) or (len(parts) == 1 and parts[0][0] == "id")):
                continue
            self.pos.setdefault(name, []).append(m.start())
            self.rhs.setdefault(name, []).append(parts)

    def lookup(self, name: str, before: int) -> Optional[list]:
        positions = self.pos.get(name)
        if not positions:
            return None
        idx = bisect.bisect_left(positions, before) - 1
        if idx < 0:
            return None
        # minified one/two-letter locals are reused everywhere: only trust a very close assignment
        if len(name) <= 2 and before - positions[idx] > 600:
            return None
        return self.rhs[name][idx]


def _render(parts: list, syms: _Symbols, at: int, seen: frozenset) -> str:
    out = []
    for kind, val in parts:
        if kind == "lit":
            out.append(val)
        elif kind == "tpl":
            out.append(_render(val, syms, at, seen))
        else:
            last = val.rsplit(".", 1)[-1]
            if val == "?" or last in seen:
                out.append(_HOLE)
                continue
            rhs = syms.lookup(last, at)
            out.append(_render(rhs, syms, at, seen | {last}) if rhs is not None else _HOLE)
    return "".join(out)


def _to_path(url: str) -> Tuple[str, str]:
    """Rendered URL with holes -> (origin, path template) or ("", "") when it is not an API-looking path."""
    url = url.strip()
    # leading hole = base URL variable we could not resolve (environment.apiUrl, hostServer...)
    url = url.lstrip(_HOLE)
    origin = ""
    m = re.match(r"^(https?:)?//([A-Za-z0-9.\-]+(?::\d+)?)", url)
    if m:
        origin = f"{m.group(1) or 'https:'}//{m.group(2)}"
        url = url[m.end():]
    if url.startswith("./"):
        url = url[1:]
    elif url == ".":
        url = "/"
    url = re.split(r"[?#]", url, maxsplit=1)[0]
    if not url.startswith("/"):
        if re.match(r"^(api|rest|v\d+|graphql)(/|$)", url):
            url = "/" + url
        else:
            return "", ""
    if any(ch.isspace() for ch in url) or len(url) > 200 or "<" in url or ">" in url:
        return "", ""
    segs = []
    for seg in url.split("/"):
        if not seg:
            continue
        if seg.strip(_HOLE) == "":
            segs.append("{id}")            # whole segment is a variable: a parameter
        else:
            segs.append(seg.replace(_HOLE, ""))  # `"/whoami" + query` -> keep the literal part
    path = "/" + "/".join(segs)
    if path == "/" or _STATIC_EXT_RE.search(path) or _STATIC_DIR_RE.match(path):
        return "", ""
    return origin, path


def extract_api_calls(text: str, max_bytes: int = 6_000_000) -> List[ApiCall]:
    text = text[:max_bytes]
    syms = _Symbols(text)
    found: Dict[Tuple[str, str, str], ApiCall] = {}

    def add(method: str, parts: list, at: int, end: int) -> None:
        if not parts:
            return
        origin, path = _to_path(_render(parts, syms, at, frozenset()))
        if not path:
            return
        key = (method, origin, path)
        if key not in found:
            found[key] = ApiCall(method=method, path=path, absolute_origin=origin,
                                 evidence=text[max(0, at - 30):min(len(text), end + 10)].replace("\n", " ")[:160])

    for m in _CALL_RE.finditer(text):
        start = m.end()
        parts, end = parse_expr(text, start)
        if m.group("m"):
            method = m.group("m").upper()
        elif m.group("req"):
            method = m.group("rm").upper()
        else:
            # fetch(url, {method: "POST"}) / axios(url) — look for a method option right after the URL
            opt = _METHOD_OPT_RE.search(text, end, min(len(text), end + 300))
            method = opt.group(1).upper() if opt and text[end:opt.start()].count(")") == 0 else "GET"
        add(method, parts, m.start(), end)

    for m in _AJAX_RE.finditer(text):
        window = text[m.end():m.end() + 600]
        um = _AJAX_URL_RE.search(window)
        if not um:
            continue
        parts, end = parse_expr(text, m.end() + um.end(), stop=",}")
        tm = _AJAX_TYPE_RE.search(window)
        add(tm.group(1).upper() if tm else "GET", parts, m.start(), end)
    return list(found.values())
