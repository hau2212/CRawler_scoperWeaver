#!/usr/bin/env python3
"""ARTEX V7 operator control for the containerised crawler-poc runtime.

This wrapper runs the unchanged crawler-poc V7 tools (manager/proxy_manager.py,
manager/register_sessions.py) inside a Linux container, so the strict 0600/0700
permission checks of V7 hold even when the host is Windows. It only changes
module-level settings that the original tools hard-code for one Linux machine:

  * proxy_manager.END_PORT    -> ARTEX_OPERATOR_PORT_END (ports published by compose)
  * register_sessions.REGISTRY -> <ARTEX data volume>/crawl-sessions

The proxies still listen on 127.0.0.1 exactly as on Linux. `serve` (the container's
main process) forwards <container IP>:<port> to 127.0.0.1:<port> for the published
range, so Docker can publish the ports and ARTEX reaches them through
http://host.docker.internal:<port>.

Subcommands (all print plain text; `status --json` prints JSON):
  init                      prepare project policy + registry directories
  project-add / project-list / project-remove
  proxy                     run the V7 proxy manager (interactive or scripted)
  stop                      stop running proxy managers (and their proxies)
  status                    list batches, proxies and registrations
  register                  register a running batch with ARTEX
  manifest                  print a batch manifest (sessions.json, no secrets)
  purge                     remove all operator batches and ARTEX registrations
  logs                      tail the latest proxy manager and proxy logs
  serve                     keep the container alive
"""

import argparse
import asyncio
import builtins
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

POC = Path(os.environ.get("ARTEX_POC_DIR", "/opt/crawler-poc"))
MANAGER = POC / "manager"
SESSIONS = POC / "configs" / "sessions"
PORT_LEDGER = POC / "configs" / "port-ledger"
RUN_DIR = POC / "logs" / "managers"
DATA = Path(os.environ.get("ARTEX_DATA_DIR", "/artex-data"))
PROJECTS_DIR = DATA / "crawl-projects"
PROJECTS = PROJECTS_DIR / "projects.json"
REGISTRY = DATA / "crawl-sessions"
KEYS = DATA / "crawl-proof-keys"
CHECKER = os.environ.get("ARTEX_SCOPE_CHECKER", "/usr/local/bin/crawlscope-check")
IDENT = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

DEFAULT_POLICY = {
    "schema_version": "7.0",
    "defaults": {
        "supported_protocols": ["http", "https"],
        "allowed_methods": ["GET", "HEAD"],
        "verify_upstream_tls": True,
        "enforce_scope": True,
        "proxy_authentication": True,
        "crawl_proof": True,
        "allow_out_of_scope_redirect": False,
        "allow_destructive_actions": False,
    },
    "projects": {},
}

sys.path.insert(0, str(MANAGER))
os.environ.setdefault("ARTEX_PROJECT_CONFIG", str(PROJECTS))
os.environ.setdefault("ARTEX_SCOPE_CHECKER", CHECKER)


def say(msg):
    print(msg, flush=True)


def fail(msg, code=1):
    print("ERROR: " + msg, file=sys.stderr, flush=True)
    sys.exit(code)


def private_dir(path):
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        fail(f"unsafe directory: {path}")
    os.chmod(path, 0o700)


def write_private(path, data):
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def pid_alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # A zombie still answers kill(0); treat it as dead.
    try:
        state = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0]
        return state != "Z"
    except OSError:
        return False


# ---------------------------------------------------------------- init

def cmd_init(_args):
    os.umask(0o077)
    private_dir(PROJECTS_DIR)
    if not PROJECTS.exists():
        write_private(PROJECTS, json.dumps(DEFAULT_POLICY, indent=2) + "\n")
        say(f"created {PROJECTS} (no projects yet)")
    else:
        os.chmod(PROJECTS, 0o600)
        say(f"kept {PROJECTS}")
    for d in (REGISTRY, KEYS, DATA / "crawl-reservations", DATA / "crawl-bindings"):
        private_dir(d)
    for d in (SESSIONS, PORT_LEDGER, RUN_DIR):
        private_dir(d)
    check_policy_file()
    say("INIT OK")


def load_policy():
    if not PROJECTS.exists():
        fail("project policy missing: run init")
    return json.loads(PROJECTS.read_text(encoding="utf-8"))


def check_policy_file():
    # Same loader ARTEX uses: an empty `projects` map is valid.
    data = load_policy()
    if data.get("schema_version") != "7.0":
        fail("unsupported projects.json schema")
    return data


def run_checker(project_id):
    res = subprocess.run([CHECKER, str(PROJECTS), project_id],
                         capture_output=True, text=True, timeout=10)
    if res.returncode != 0:
        fail(f"crawlscope-check rejected {project_id}: {res.stderr.strip()}")
    return json.loads(res.stdout)


# ---------------------------------------------------------------- projects

def canonical_target(value):
    from target_validation import valid_dynamic_target
    value = (value or "").strip().rstrip("/")
    if not valid_dynamic_target(value):
        fail("target must be an origin like http://host.docker.internal:5000 "
             "(scheme://host[:port], no path)")
    return value


def cmd_project_add(args):
    if not IDENT.fullmatch(args.id):
        fail("project id: letters, digits, _ and - only")
    target = canonical_target(args.target)
    methods = [m.upper() for m in (args.methods or ["GET", "HEAD", "POST"])]
    for m in methods:
        if m not in ("GET", "HEAD", "POST"):
            fail(f"unsupported method {m}")
    posts = []
    for p in args.post_path or []:
        p = p.strip()
        if not p.startswith("/") or "//" in p or "?" in p or "#" in p:
            fail(f"invalid POST path {p!r}")
        posts.append(p)
    if "POST" not in methods:
        posts = []
    data = check_policy_file()
    project = {
        "enabled": True,
        "target_url": target,
        "allowed_origins": [target],
        "allowed_methods": methods,
    }
    if posts:
        project["allowed_post_paths"] = posts
    if args.write_policy == "lab_full":
        if os.environ.get("ARTEX_CRAWL_LAB_WRITES") != "1":
            fail("write policy lab_full needs ARTEX_CRAWL_LAB_WRITES=1 "
                 "(set it in repo .env, then restart the stack)")
        project["write_policy"] = "lab_full"
    old = PROJECTS.read_text(encoding="utf-8")
    data["projects"][args.id] = project
    write_private(PROJECTS, json.dumps(data, indent=2) + "\n")
    try:
        policy = run_checker(args.id)
    except SystemExit:
        write_private(PROJECTS, old)
        raise
    say(f"PROJECT {args.id} OK target={policy['target_url']} "
        f"writes={policy.get('write_policy') or 'read_only'} "
        f"methods={','.join(policy['allowed_methods'])} "
        f"post={','.join(policy.get('allowed_post_paths') or []) or '-'}")


def cmd_project_list(args):
    data = check_policy_file()
    if args.json:
        print(json.dumps(data["projects"]))
        return
    if not data["projects"]:
        say("(no projects)")
    for pid, p in sorted(data["projects"].items()):
        say(f"{pid}\t{'enabled' if p.get('enabled') else 'disabled'}\t{p.get('target_url')}\t"
            f"{p.get('write_policy') or 'read_only'}\t"
            f"{','.join(p.get('allowed_methods') or [])}\t"
            f"{','.join(p.get('allowed_post_paths') or []) or '-'}")


def cmd_project_remove(args):
    data = check_policy_file()
    if args.id not in data["projects"]:
        fail(f"no project {args.id}")
    del data["projects"][args.id]
    write_private(PROJECTS, json.dumps(data, indent=2) + "\n")
    say(f"REMOVED {args.id}")


# ---------------------------------------------------------------- proxy manager

def load_proxy_manager():
    import proxy_manager as pm
    pm.END_PORT = int(os.environ.get("ARTEX_OPERATOR_PORT_END", "8120"))
    return pm


def cmd_proxy(args):
    os.umask(0o077)
    private_dir(RUN_DIR)
    pm = load_proxy_manager()
    marker = RUN_DIR / f"{os.getpid()}.json"
    state = {"pid": os.getpid(), "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "batch": None, "project": args.project}

    original = pm.ProxyManager

    class TrackedManager(original):
        def __init__(self):
            super().__init__()
            state["batch"] = self.batch_id
            write_private(marker, json.dumps(state))
            say(f"BATCH {self.batch_id}")

    pm.ProxyManager = TrackedManager

    if args.project:
        # Scripted mode: answer the original prompts in order and echo them.
        target = canonical_target(args.target)
        accounts = []
        for item in args.account or []:
            # ACCOUNT:ROLE where ACCOUNT is a tag (admin01) or the real login
            # username / email (admin@juice-sh.op); the role is the last segment.
            if ":" in item:
                tag, _, role = item.rpartition(":")
            else:
                tag, role = item, ""
            accounts.append((tag.strip(), role.strip() or "user"))
        if not 1 <= len(accounts) <= 2:
            fail("give 1 or 2 --account ACCOUNT:ROLE (ACCOUNT = tag or login username/email)")
        answers = [args.project, target, str(len(accounts))]
        for tag, role in accounts:
            answers += [tag, role]
        answers.append("y")
        feed = iter(answers)

        def scripted_input(prompt=""):
            value = next(feed)
            print(f"{prompt}{value}", flush=True)
            return value

        builtins.input = scripted_input

    def on_term(_sig, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        pm.main()
    finally:
        marker.unlink(missing_ok=True)


def managers():
    out = []
    if RUN_DIR.is_dir():
        for path in RUN_DIR.glob("*.json"):
            try:
                st = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if pid_alive(st.get("pid")):
                out.append(st)
            else:
                path.unlink(missing_ok=True)
    return out


def cmd_stop(args):
    found = [m for m in managers() if not args.batch or m.get("batch") == args.batch]
    if not found:
        say("no running proxy manager")
        return
    for m in found:
        os.kill(m["pid"], signal.SIGTERM)
        say(f"stopping manager pid={m['pid']} batch={m.get('batch')}")
    deadline = time.time() + 15
    while time.time() < deadline and any(pid_alive(m["pid"]) for m in found):
        time.sleep(0.5)
    say("STOPPED" if not any(pid_alive(m["pid"]) for m in found) else "WARN: still running")


# ---------------------------------------------------------------- status / manifest

def batches():
    rows = []
    if not SESSIONS.is_dir():
        return rows
    running = {m.get("batch"): m for m in managers()}
    for d in sorted(SESSIONS.iterdir(), key=lambda p: p.stat().st_mtime):
        man = d / "sessions.json"
        if not d.is_dir() or not man.exists():
            continue
        try:
            sessions = json.loads(man.read_text(encoding="utf-8"))
        except ValueError:
            continue
        items = []
        for s in sessions:
            items.append({
                "session_id": s.get("session_id"),
                "project_id": s.get("project_id"),
                "account_tag": s.get("account_tag"),
                "login_username": s.get("login_username"),
                "role_tag": s.get("role_tag"),
                "proxy_url": s.get("proxy_url"),
                "target_url": s.get("target_url"),
                "proxy_alive": pid_alive(s.get("pid")),
                "registered": (REGISTRY / f"{s.get('session_id')}.json").exists(),
            })
        rows.append({"batch": d.name, "manager_running": d.name in running,
                     "created": time.strftime("%Y-%m-%d %H:%M:%S",
                                              time.localtime(man.stat().st_mtime)),
                     "sessions": items})
    return rows


def pick_batch(name):
    rows = batches()
    if not rows:
        fail("no proxy batch yet: start the proxy manager first")
    if name in (None, "", "latest"):
        return rows[-1]
    for r in rows:
        if r["batch"] == name:
            return r
    fail(f"no batch {name}")


def cmd_status(args):
    rows = batches()
    if args.json:
        print(json.dumps(rows))
        return
    if not rows:
        say("(no proxy batches)")
    for r in rows:
        say(f"batch {r['batch']}  created {r['created']}  manager "
            f"{'RUNNING' if r['manager_running'] else 'stopped'}")
        for s in r["sessions"]:
            say(f"   {s['account_tag']:<14} {s['role_tag']:<10} {s['proxy_url']:<32} "
                f"proxy={'UP' if s['proxy_alive'] else 'down'} "
                f"registered={'yes' if s['registered'] else 'no'}  {s['target_url']}"
                + (f"  login={s['login_username']}" if s.get("login_username") else ""))


def cmd_manifest(args):
    r = pick_batch(args.batch)
    print((SESSIONS / r["batch"] / "sessions.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- register

def cmd_register(args):
    os.umask(0o077)
    r = pick_batch(args.batch)
    if not all(s["proxy_alive"] for s in r["sessions"]):
        fail("proxies of this batch are not running: start the proxy manager again")
    if all(s["registered"] for s in r["sessions"]):
        say(f"batch {r['batch']} already registered")
        say("PASS: Session registration completed")
        return
    import register_sessions as rs
    rs.REGISTRY = REGISTRY
    sys.argv = ["register_sessions.py", str(SESSIONS / r["batch"] / "sessions.json")]
    rs.main()


# ---------------------------------------------------------------- purge

def cmd_purge(_args):
    for m in managers():
        os.kill(m["pid"], signal.SIGTERM)
    time.sleep(2)
    for d in (SESSIONS, PORT_LEDGER, RUN_DIR):
        if d.is_dir():
            for child in d.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink(missing_ok=True)
    removed = 0
    for d, pattern in ((REGISTRY, "*.json"), (KEYS, "*.key"),
                       (DATA / "crawl-reservations", "*.lock")):
        if d.is_dir():
            for f in d.glob(pattern):
                f.unlink(missing_ok=True)
                removed += 1
    say(f"PURGED operator batches and {removed} registry files")


async def _pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            writer.close()
        except (ConnectionError, OSError):
            pass


def _forwarder(port):
    async def handle(client_r, client_w):
        try:
            up_r, up_w = await asyncio.open_connection("127.0.0.1", port)
        except OSError:
            client_w.close()  # no proxy on this port yet
            return
        await asyncio.gather(_pipe(client_r, up_w), _pipe(up_r, client_w))
    return handle


def container_addresses():
    import socket
    addrs = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addrs.add(info[4][0])
    except OSError:
        pass
    try:
        # Route lookup only: a UDP connect sends no packet.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            addrs.add(probe.getsockname()[0])
    except OSError:
        pass
    return sorted(a for a in addrs if not a.startswith("127.") and a != "0.0.0.0")


async def _serve(ports):
    addrs = container_addresses()
    servers = []
    for addr in addrs:
        for port in ports:
            servers.append(await asyncio.start_server(_forwarder(port), addr, port))
    say(f"operator ready: forwarding {addrs} ports {ports[0]}-{ports[-1]} -> 127.0.0.1")
    await asyncio.Event().wait()


def cmd_logs(_args):
    logs = POC / "logs"
    managers_logs = sorted(logs.glob("manager-*.log"), key=lambda p: p.stat().st_mtime)
    if not managers_logs:
        say("(no proxy manager log yet)")
    for path in managers_logs[-1:]:
        say(f"== {path}")
        say("\n".join(path.read_text(errors="replace").splitlines()[-60:]))
    batches_dirs = sorted((logs / "proxy").glob("*"), key=lambda p: p.stat().st_mtime) if (logs / "proxy").is_dir() else []
    for d in batches_dirs[-1:]:
        for path in sorted(d.glob("*.log")):
            say(f"== {path}")
            say("\n".join(path.read_text(errors="replace").splitlines()[-25:]))


def cmd_serve(_args):
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    start = 8081
    end = int(os.environ.get("ARTEX_OPERATOR_PORT_END", "8120"))
    if not container_addresses():
        say("operator ready (no container address found: forwarding disabled)")
        while True:
            time.sleep(3600)
    asyncio.run(_serve(list(range(start, end + 1))))


def main():
    ap = argparse.ArgumentParser(prog="opctl")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    p = sub.add_parser("project-add")
    p.add_argument("--id", required=True)
    p.add_argument("--target", required=True)
    p.add_argument("--methods", nargs="*")
    p.add_argument("--post-path", action="append")
    p.add_argument("--write-policy", choices=("read_only", "lab_full"), default="read_only",
                   help="lab_full: forward every method on every in-scope path (disposable "
                        "lab only; needs ARTEX_CRAWL_LAB_WRITES=1 for ARTEX and the operator)")
    p = sub.add_parser("project-list")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("project-remove")
    p.add_argument("--id", required=True)
    p = sub.add_parser("proxy")
    p.add_argument("--project")
    p.add_argument("--target")
    p.add_argument("--account", action="append",
                   help="ACCOUNT:ROLE (1 or 2). ACCOUNT = a tag (admin01) or the login "
                        "username/email (admin@juice-sh.op), which then pre-fills the crawl form")
    p = sub.add_parser("stop")
    p.add_argument("--batch")
    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("register")
    p.add_argument("--batch", default="latest")
    p = sub.add_parser("manifest")
    p.add_argument("--batch", default="latest")
    sub.add_parser("purge")
    sub.add_parser("logs")
    sub.add_parser("serve")
    args = ap.parse_args()
    {
        "init": cmd_init, "project-add": cmd_project_add,
        "project-list": cmd_project_list, "project-remove": cmd_project_remove,
        "proxy": cmd_proxy, "stop": cmd_stop, "status": cmd_status,
        "register": cmd_register, "manifest": cmd_manifest,
        "purge": cmd_purge, "logs": cmd_logs, "serve": cmd_serve,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
