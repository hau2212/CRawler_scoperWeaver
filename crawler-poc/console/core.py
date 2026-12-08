"""Crawl console core: tagging proxies, registration into Artex, monitoring.

One process replaces the manual chain proxy_manager.py -> register_sessions.py ->
copy manifest. It runs on the operator's machine (Windows or Linux), outside the
Artex container, so an agent inside Artex can never mint or change a session:
that trust boundary from V6.2 is kept, only the manual steps are gone.
"""
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent          # crawler-poc/
ADDON = BASE_DIR / "proxy" / "tag_proxy_v4.py"
RUNTIME = BASE_DIR / "runtime"                             # gitignored
LEGACY_CONFIGS = BASE_DIR / "configs" / "sessions"         # proxy_manager.py output

LISTEN_HOST = "127.0.0.1"
START_PORT, END_PORT = 8081, 8180
MAX_ACCOUNTS = 2                                           # Artex web form limit

IDENT = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
# Must match server/crawl_binding.go (V6.2 policy: local HTTP labs only).
LAB_TARGET = re.compile(r"^http://host\.docker\.internal:(5000|51[0-9]{2})/?$")
WRITE_PATH = re.compile(r"^/[\x21-\x7e]{0,255}$")

# Keys Artex stores and compares (server/crawl_session.go: CrawlSession).
ARTEX_KEYS = ("session_id", "project_id", "account_tag", "role_tag",
              "proxy_port", "proxy_url", "target_url", "pid")

MITMDUMP_BOOT = ("import sys; from mitmproxy.tools.main import mitmdump; "
                 "sys.argv[0] = 'mitmdump'; sys.exit(mitmdump())")


class ConsoleError(Exception):
    """Error whose message is shown to the operator."""


def now():
    return datetime.now().isoformat(timespec="seconds")


def write_private(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


# --------------------------------------------------------------------------- validation
def validate_batch_request(body):
    project = str(body.get("project_id", "")).strip()
    target = str(body.get("target_url", "")).strip()
    policy = body.get("write_policy", "read_only")
    allow = body.get("write_allow") or ["/login", "/logout"]
    accounts = body.get("accounts") or []

    if not IDENT.fullmatch(project):
        raise ConsoleError("Project ID chỉ gồm chữ, số, '-' và '_' (1–128 ký tự).")
    if not LAB_TARGET.fullmatch(target):
        raise ConsoleError("Target phải là http://host.docker.internal:5000 hoặc cổng 5100–5199 (chính sách V6.2 của Artex).")
    if policy not in ("read_only", "lab_full"):
        raise ConsoleError("Chính sách ghi không hợp lệ.")
    if (not isinstance(allow, list) or len(allow) > 32
            or not all(isinstance(p, str) and WRITE_PATH.fullmatch(p.strip()) for p in allow)):
        raise ConsoleError("Đường dẫn được phép POST phải bắt đầu bằng '/', mỗi dòng một đường dẫn (tối đa 32).")
    if not 1 <= len(accounts) <= MAX_ACCOUNTS:
        raise ConsoleError(f"Mỗi batch có 1–{MAX_ACCOUNTS} tài khoản (giới hạn của form API Crawling).")

    clean = []
    for acc in accounts:
        account = str(acc.get("account_tag", "")).strip()
        role = str(acc.get("role_tag", "")).strip()
        if not IDENT.fullmatch(account) or not IDENT.fullmatch(role):
            raise ConsoleError(f"Account/Role tag '{account}/{role}' chỉ gồm chữ, số, '-' và '_'.")
        clean.append({"account_tag": account, "role_tag": role})
    if len({a["account_tag"] for a in clean}) != len(clean):
        raise ConsoleError("Hai tài khoản trong một batch không được trùng Account tag.")

    return {"project_id": project, "target_url": target.rstrip("/"),
            "write_policy": policy, "write_allow": [p.strip() for p in allow], "accounts": clean}


# --------------------------------------------------------------------------- proxy identity
def fetch_identity(port, timeout=3):
    conn = http.client.HTTPConnection(LISTEN_HOST, port, timeout=timeout)
    try:
        conn.request("GET", "http://artex-session.invalid/identity",
                     headers={"Host": "artex-session.invalid"})
        resp = conn.getresponse()
        body = resp.read(16385)
        if resp.status != 200 or len(body) > 16384:
            raise ConsoleError(f"proxy {port}: identity HTTP {resp.status}")
        return json.loads(body)
    finally:
        conn.close()


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((LISTEN_HOST, port))
            return True
        except OSError:
            return False


# --------------------------------------------------------------------------- Artex link
class ArtexLink:
    """Writes registered sessions where Artex reads them and reports their state.

    mode "docker": Artex runs in Docker with /app/data in a volume (Docker Desktop on
    Windows; also fine on Linux). Files are written with `docker exec`, owned by root,
    dirs 0700 / files 0600, exactly what server/crawl_session.go accepts.
    mode "dir": Artex reads a host directory (the original V6.2 Linux setup,
    <ARTEX>/data bind-mounted). The console must then run as root.
    """

    DIRS = ("crawl-sessions", "crawl-bindings", "crawl-reservations")

    def __init__(self, mode="docker", data_dir=None, service="artex"):
        self.mode = mode
        self.data_dir = Path(data_dir) if data_dir else None
        self.service = service
        self._docker = None

    # ---- docker helpers
    def docker(self):
        if self._docker:
            return self._docker
        candidates = ["docker", "docker.exe",
                      "/mnt/c/Program Files/Docker/Docker/resources/bin/docker.exe"]
        for c in candidates:
            exe = shutil.which(c) or (c if os.path.isfile(c) else None)
            if not exe:
                continue
            try:
                r = subprocess.run([exe, "version", "--format", "{{.Server.Version}}"],
                                   capture_output=True, text=True, timeout=15)
                if r.returncode == 0:
                    self._docker = exe
                    return exe
            except (OSError, subprocess.TimeoutExpired):
                continue
        raise ConsoleError("Không tìm thấy Docker đang chạy (bật Docker Desktop).")

    def container(self):
        r = subprocess.run([self.docker(), "ps", "-q", "--filter",
                            f"label=com.docker.compose.service={self.service}"],
                           capture_output=True, text=True, timeout=15)
        cid = (r.stdout or "").split()
        if not cid:
            raise ConsoleError("Container Artex chưa chạy: `docker compose up -d` trong thư mục repo.")
        return cid[0]

    def sh(self, script, stdin=None):
        r = subprocess.run([self.docker(), "exec", "-i", self.container(), "sh", "-c", script],
                           input=stdin, capture_output=True, text=True, timeout=30)
        return r.returncode, (r.stdout or ""), (r.stderr or "")

    # ---- write
    def ensure_dirs(self):
        if self.mode == "dir":
            for d in self.DIRS:
                p = self.data_dir / d
                p.mkdir(parents=True, exist_ok=True)
                os.chmod(p, 0o700)
            return
        dirs = " ".join(f"/app/data/{d}" for d in self.DIRS)
        rc, _, err = self.sh(f"mkdir -p {dirs} && chown root:root {dirs} && chmod 700 {dirs}")
        if rc != 0:
            raise ConsoleError(f"Không tạo được thư mục trong container: {err.strip()}")

    def register(self, session):
        sid = session["session_id"]
        if not IDENT.fullmatch(sid):
            raise ConsoleError("session_id không hợp lệ")
        payload = json.dumps({k: session[k] for k in ARTEX_KEYS}, indent=2)
        self.ensure_dirs()
        if self.mode == "dir":
            path = self.data_dir / "crawl-sessions" / f"{sid}.json"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)   # never overwrite
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            return
        target = f"/app/data/crawl-sessions/{sid}.json"
        rc, _, err = self.sh(
            f"set -e; [ ! -e {target} ] || exit 3; umask 077; cat > {target}.tmp; "
            f"chown root:root {target}.tmp; chmod 600 {target}.tmp; mv {target}.tmp {target}",
            stdin=payload)
        if rc == 3:
            raise ConsoleError(f"Session {sid} đã có trong Artex (không ghi đè).")
        if rc != 0:
            raise ConsoleError(f"Ghi session vào Artex thất bại: {err.strip()}")

    # ---- read
    def status(self):
        """{session_id: {"registered": bool, "reserved": bool, "task_id": str|None}}"""
        out = {}
        try:
            if self.mode == "dir":
                sessions = [p.stem for p in (self.data_dir / "crawl-sessions").glob("*.json")]
                reserved = [p.stem for p in (self.data_dir / "crawl-reservations").glob("*.lock")]
                bindings = [json.loads(p.read_text()) for p in (self.data_dir / "crawl-bindings").glob("*.json")]
            else:
                rc, txt, _ = self.sh(
                    "cd /app/data 2>/dev/null || exit 0; echo '#S'; ls crawl-sessions 2>/dev/null; "
                    "echo '#R'; ls crawl-reservations 2>/dev/null; echo '#B'; "
                    "for f in crawl-bindings/*.json; do [ -f \"$f\" ] && tr -d '\\n' < \"$f\" && echo; done")
                part, sessions, reserved, bindings = None, [], [], []
                for line in txt.splitlines():
                    line = line.strip()
                    if line in ("#S", "#R", "#B"):
                        part = line
                    elif line and part == "#S" and line.endswith(".json"):
                        sessions.append(line[:-5])
                    elif line and part == "#R" and line.endswith(".lock"):
                        reserved.append(line[:-5])
                    elif line and part == "#B":
                        try:
                            bindings.append(json.loads(line))
                        except ValueError:
                            pass
            task_of = {b.get("session_id"): b.get("task_id") for b in bindings}
            for sid in set(sessions) | set(reserved):
                out[sid] = {"registered": sid in sessions, "reserved": sid in reserved,
                            "task_id": task_of.get(sid)}
            return {"ok": True, "sessions": out}
        except (ConsoleError, OSError, subprocess.TimeoutExpired) as e:
            return {"ok": False, "error": str(e), "sessions": out}


# --------------------------------------------------------------------------- monitor
TAG_LINE = re.compile(r"^\[(TAGGED|DENIED)\] (\S+) (\S+)")


def read_log(path, tail=60):
    stats = {"tagged": 0, "denied": 0, "blocked": 0}
    endpoints = {}
    lines = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.rstrip("\n")
                lines.append(line)
                m = TAG_LINE.match(line)
                if m:
                    kind, method, ep = m.groups()
                    stats["tagged" if kind == "TAGGED" else "denied"] += 1
                    key = f"{method} {ep}"
                    e = endpoints.setdefault(key, {"method": method, "path": ep, "count": 0, "denied": False})
                    e["count"] += 1
                    e["denied"] = e["denied"] or kind == "DENIED"
                elif line.startswith("[BLOCKED]"):
                    stats["blocked"] += 1
    except FileNotFoundError:
        pass
    eps = sorted(endpoints.values(), key=lambda e: (e["path"], e["method"]))
    return {"stats": stats, "endpoints": eps, "tail": lines[-tail:]}


# --------------------------------------------------------------------------- manager
class Console:
    def __init__(self, artex, upstream="http://127.0.0.1:8788"):
        self.artex = artex
        self.upstream = upstream
        self.lock = threading.RLock()
        self.procs = {}            # session_id -> Popen
        self.batches = {}          # batch_id -> batch dict
        RUNTIME.mkdir(parents=True, exist_ok=True)
        self._load()

    # ---- persistence
    def _batch_file(self, bid):
        return RUNTIME / "batches" / bid / "batch.json"

    def _save(self, batch):
        write_private(self._batch_file(batch["id"]), json.dumps(batch, indent=2))

    def _load(self):
        for f in sorted((RUNTIME / "batches").glob("*/batch.json")):
            try:
                b = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            for s in b["sessions"]:
                s["running"] = False            # proxies do not survive a console restart
            b["state"] = "stopped" if b.get("state") != "deleted" else b["state"]
            self.batches[b["id"]] = b

    # ---- ports
    def _used_ports(self):
        ports = set()
        for b in self.batches.values():
            ports |= {s["proxy_port"] for s in b["sessions"]}
        for f in LEGACY_CONFIGS.glob("*/*.json"):       # proxy_manager.py history
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            for rec in data if isinstance(data, list) else [data]:
                if isinstance(rec, dict) and isinstance(rec.get("proxy_port"), int):
                    ports.add(rec["proxy_port"])
        return ports

    def _allocate(self, taken):
        retired = self._used_ports() | taken
        for port in range(START_PORT, END_PORT + 1):
            if port not in retired and port_free(port):
                return port
        raise ConsoleError("Hết cổng 8081–8180: xoá các batch cũ đã dừng để giải phóng cổng.")

    # ---- step 1: proxies
    def create_batch(self, body):
        req = validate_batch_request(body)
        with self.lock:
            bid = uuid.uuid4().hex[:12]
            batch = {"id": bid, "created_at": now(), "state": "starting", **{
                k: req[k] for k in ("project_id", "target_url", "write_policy", "write_allow")},
                "sessions": []}
            self.batches[bid] = batch
            taken = set()
            try:
                for acc in req["accounts"]:
                    port = self._allocate(taken)
                    taken.add(port)
                    batch["sessions"].append(self._start_proxy(batch, acc, port))
                batch["state"] = "running"
            except Exception:
                self._stop(batch)
                batch["state"] = "failed"
                self._save(batch)
                raise
            self._save(batch)
            return batch

    def _start_proxy(self, batch, acc, port):
        sid = uuid.uuid4().hex[:12]
        bdir = RUNTIME / "batches" / batch["id"]
        cfg_path = bdir / f"{sid}.config.json"
        log_path = bdir / f"{sid}.log"
        config = {"project_id": batch["project_id"], "session_id": sid,
                  "target_url": batch["target_url"], "account_tag": acc["account_tag"],
                  "role_tag": acc["role_tag"], "proxy_port": port,
                  "write_policy": batch["write_policy"], "write_allow": batch["write_allow"]}
        write_private(cfg_path, json.dumps(config, indent=2))

        env = dict(os.environ, CRAWL_CONFIG=str(cfg_path), PYTHONUNBUFFERED="1",
                   PYTHONIOENCODING="utf-8")
        cmd = [sys.executable, "-c", MITMDUMP_BOOT, "--mode", f"upstream:{self.upstream}",
               "--listen-host", LISTEN_HOST, "--listen-port", str(port),
               "--set", "connection_strategy=lazy", "-s", str(ADDON)]
        log = open(log_path, "w", encoding="utf-8")
        proc = subprocess.Popen(cmd, env=env, cwd=BASE_DIR, stdout=log, stderr=subprocess.STDOUT)
        self.procs[sid] = proc

        deadline = time.monotonic() + 20
        identity = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise ConsoleError(f"mitmdump cổng {port} thoát ngay (đã cài mitmproxy chưa?). Xem log: {log_path}")
            try:
                identity = fetch_identity(port, timeout=1)
                break
            except (OSError, ConsoleError, ValueError):
                time.sleep(0.3)
        if not identity or identity.get("session_id") != sid:
            raise ConsoleError(f"Proxy cổng {port} không trả lời kịp. Xem log: {log_path}")

        # The pid Artex checks is the one the proxy reports (a venv launcher on
        # Windows may sit between Popen and the interpreter).
        return {"session_id": sid, "project_id": batch["project_id"],
                "account_tag": acc["account_tag"], "role_tag": acc["role_tag"],
                "proxy_port": port, "proxy_url": f"http://host.docker.internal:{port}",
                "target_url": batch["target_url"], "pid": identity["pid"],
                "running": True, "registered_at": None, "log_file": str(log_path),
                "started_at": now()}

    def _stop(self, batch):
        for s in batch["sessions"]:
            p = self.procs.pop(s["session_id"], None)
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
            s["running"] = False

    def stop_batch(self, bid):
        with self.lock:
            b = self._get(bid)
            self._stop(b)
            b["state"] = "stopped"
            self._save(b)
            return b

    def delete_batch(self, bid):
        with self.lock:
            b = self._get(bid)
            if any(s["running"] for s in b["sessions"]):
                raise ConsoleError("Dừng proxy trước khi xoá batch.")
            shutil.rmtree(RUNTIME / "batches" / bid, ignore_errors=True)
            del self.batches[bid]

    def stop_all(self):
        with self.lock:
            for b in self.batches.values():
                if b["state"] == "running":
                    self._stop(b)
                    b["state"] = "stopped"
                    self._save(b)

    # ---- step 2: register
    def register_batch(self, bid):
        with self.lock:
            b = self._get(bid)
            results = []
            for s in b["sessions"]:
                if s.get("registered_at"):
                    results.append({"session_id": s["session_id"], "ok": True, "note": "đã đăng ký"})
                    continue
                if not s["running"]:
                    raise ConsoleError("Proxy đã dừng: tạo batch mới (session không dùng lại được).")
                ident = fetch_identity(s["proxy_port"])
                for k in ARTEX_KEYS:
                    if ident.get(k) != s[k]:
                        raise ConsoleError(f"Danh tính proxy {s['proxy_port']} không khớp ở '{k}'.")
                self.artex.register(s)
                s["registered_at"] = now()
                results.append({"session_id": s["session_id"], "ok": True})
            self._save(b)
            return results

    def manifest(self, bid):
        b = self._get(bid)
        if not all(s.get("registered_at") for s in b["sessions"]):
            raise ConsoleError("Đăng ký batch với Artex (bước 2) trước khi tải manifest.")
        return [{**{k: s[k] for k in ARTEX_KEYS},
                 "write_policy": b["write_policy"], "write_allow": b["write_allow"]}
                for s in b["sessions"]]

    # ---- state
    def _get(self, bid):
        b = self.batches.get(bid)
        if not b:
            raise ConsoleError("Không tìm thấy batch.")
        return b

    def snapshot(self):
        with self.lock:
            artex = self.artex.status()
            batches = []
            for b in sorted(self.batches.values(), key=lambda x: x["created_at"], reverse=True):
                sessions = []
                for s in b["sessions"]:
                    p = self.procs.get(s["session_id"])
                    alive = bool(p and p.poll() is None)
                    if s["running"] and not alive:
                        s["running"] = False
                    mon = read_log(s["log_file"], tail=0)
                    sessions.append({**{k: s[k] for k in ARTEX_KEYS},
                                     "running": alive, "registered_at": s.get("registered_at"),
                                     "artex": artex["sessions"].get(s["session_id"]),
                                     "stats": mon["stats"], "endpoint_count": len(mon["endpoints"])})
                if b["state"] == "running" and not any(x["running"] for x in sessions):
                    b["state"] = "stopped"
                batches.append({k: b[k] for k in ("id", "created_at", "state", "project_id",
                                                  "target_url", "write_policy", "write_allow")}
                               | {"sessions": sessions})
            return {"artex": {"ok": artex["ok"], "error": artex.get("error"), "mode": self.artex.mode},
                    "upstream": self.upstream, "batches": batches}

    def session_monitor(self, sid):
        for b in self.batches.values():
            for s in b["sessions"]:
                if s["session_id"] == sid:
                    return read_log(s["log_file"], tail=80)
        raise ConsoleError("Không tìm thấy session.")
