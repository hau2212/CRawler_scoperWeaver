import os
import re
import json
import socket
import subprocess
import sys
import time
import uuid

from pathlib import Path
from datetime import datetime
from crawl_key_store import generate_key
from project_policy import validate_project_target
from target_validation import valid_dynamic_target


BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "configs" / "sessions"
LOG_DIR = BASE_DIR / "logs" / "proxy"

MITMDUMP = BASE_DIR / ".venv" / "bin" / "mitmdump"
ADDON = BASE_DIR / "proxy" / "tag_proxy_v4.py"

UPSTREAM = os.environ.get(
    "ARTEX_CRAWL_UPSTREAM",
    "http://127.0.0.1:8788"
)
LISTEN_HOST = "127.0.0.1"
START_PORT = 8081
END_PORT = 8180


def port_available(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((LISTEN_HOST, port))
            return True
        except OSError:
            return False



PORT_LEDGER = BASE_DIR / "configs" / "port-ledger"


def historical_ports():
    ports = set()

    for path in CONFIG_DIR.glob("*/*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))

        records = data if isinstance(data, list) else [data]

        for record in records:
            port = record.get("proxy_port")
            if type(port) is int:
                ports.add(port)

    return ports


def allocate_port(used_ports):
    PORT_LEDGER.mkdir(parents=True, exist_ok=True, mode=0o700)

    retired = historical_ports()

    for port in range(START_PORT, END_PORT + 1):
        if port in used_ports or port in retired:
            continue

        if not port_available(port):
            continue

        lease = PORT_LEDGER / f"{port}.lock"

        try:
            fd = os.open(
                lease,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError:
            continue

        with os.fdopen(fd, "w") as file:
            file.write("allocated\\n")
            file.flush()
            os.fsync(file.fileno())

        return port

    raise RuntimeError("No unused proxy ports available")


def valid_tag(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is not None


LOGIN_MAX = 256


def valid_login(value):
    """A login username as typed on the target's login form (often an email).
    Printable, no control characters, at most 256 characters."""
    return (isinstance(value, str) and 0 < len(value) <= LOGIN_MAX and value == value.strip()
            and value.isprintable())


def tag_for_login(login, taken):
    """Derive the internal account tag (header / registry / traffic identifier, which
    stays [A-Za-z0-9_-]) from a login username: admin@juice-sh.op -> admin-juice-sh-op."""
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", login).strip("-_")[:60] or "account"
    tag, n = base, 2
    while tag in taken:
        tag, n = f"{base}-{n}", n + 1
    return tag


def parse_account(value, taken=()):
    """'admin01' -> ('admin01', None); 'admin@juice-sh.op' -> ('admin-juice-sh-op',
    'admin@juice-sh.op'). The login is carried to the session manifest so the crawl
    form fills the real login username by itself."""
    value = (value or "").strip()
    if valid_tag(value):
        return value, None
    if not valid_login(value):
        raise ValueError("Invalid account (tag or login username, max 256 printable characters)")
    return tag_for_login(value, set(taken)), value


class ProxyManager:

    def __init__(self):
        self.processes = {}
        self.used_ports = set()

        self.batch_id = uuid.uuid4().hex[:12]

        self.config_dir = CONFIG_DIR / self.batch_id
        self.log_dir = LOG_DIR / self.batch_id

        self.config_dir.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700
        )

        self.log_dir.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700
        )

    def start_proxy(
        self,
        project_id,
        target_url,
        account_tag,
        role_tag,
        login_username=None
    ):
        if not valid_tag(project_id) or not valid_dynamic_target(target_url):
            raise ValueError("Invalid project or canonical HTTP/HTTPS origin")
        target_url = target_url.rstrip("/")
        if not valid_tag(account_tag):
            raise ValueError("Invalid account tag")

        if not valid_tag(role_tag):
            raise ValueError("Invalid role tag")

        if login_username is not None and not valid_login(login_username):
            raise ValueError("Invalid login username")

        validate_project_target(project_id, target_url)

        port = allocate_port(self.used_ports)
        self.used_ports.add(port)

        session_id = uuid.uuid4().hex[:12]

        config = {
            "project_id": project_id,
            "session_id": session_id,
            "target_url": target_url,
            "account_tag": account_tag,
            "role_tag": role_tag,
            "proxy_port": port
        }
        if login_username:
            # Not a secret, never sent to the target: only pre-fills the crawl form.
            config["login_username"] = login_username

        # Secret file is separate from JSON and the exported manifest.
        generate_key(self.config_dir, session_id)
        config_path = self.config_dir / f"{session_id}.json"

        config_path.write_text(
            json.dumps(config, indent=2),
            encoding="utf-8"
        )

        config_path.chmod(0o600)

        log_path = self.log_dir / f"{session_id}.log"

        env = os.environ.copy()
        env["CRAWL_CONFIG"] = str(config_path)
        env["PYTHONUNBUFFERED"] = "1"

        command = [
            str(MITMDUMP),
            "--mode",
            f"upstream:{UPSTREAM}",
            "--listen-host",
            LISTEN_HOST,
            "--listen-port",
            str(port),
            "--set",
            "connection_strategy=lazy",
            "--set",
            "ssl_insecure=false",
            "--set",
            "ssl_verify_upstream_trusted_ca="
            + os.environ.get(
                "ARTEX_CRAWL_UPSTREAM_CA",
                str(BASE_DIR / "configs" / "tls" / "upstream-ca-bundle.pem")
            ),
            "-s",
            str(ADDON)
        ]

        with log_path.open("w") as log_file:
            process = subprocess.Popen(
                command,
                env=env,
                cwd=BASE_DIR,
                stdout=log_file,
                stderr=subprocess.STDOUT
            )

        session = {
            **config,
            "pid": process.pid,
            "proxy_url": f"http://host.docker.internal:{port}",
            "config_file": str(config_path),
            "log_file": str(log_path),
            "started_at": datetime.now().isoformat()
        }

        self.processes[session_id] = {
            "process": process,
            "session": session
        }

        deadline = time.monotonic() + 15

        while time.monotonic() < deadline:

            if process.poll() is not None:
                raise RuntimeError(
                    f"Proxy startup failed. Check {log_path}"
                )

            log_text = log_path.read_text(
                encoding="utf-8",
                errors="replace"
            )

            if f"listening at {LISTEN_HOST}:{port}" in log_text:
                with socket.socket() as sock:
                    sock.settimeout(0.5)

                    if sock.connect_ex((LISTEN_HOST, port)) == 0:
                        print(
                            f"[STARTED] {account_tag} | "
                            f"{role_tag} | Port {port}"
                        )
                        return session

            time.sleep(0.3)

        raise RuntimeError(
            f"Proxy startup timeout. Check {log_path}"
        )

    def stop_all(self):

        for item in self.processes.values():
            process = item["process"]

            if process.poll() is None:
                process.terminate()

        for item in self.processes.values():
            process = item["process"]

            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

        self.processes.clear()
        self.used_ports.clear()

        print("[STOPPED] All managed proxies")


def main():

    os.umask(0o077)

    print("=" * 60)
    print("ARTEX DYNAMIC HTTP/HTTPS CRAWLING MANAGER V7")
    print("=" * 60)

    project_id = input("Project ID: ").strip()
    target_url = input("Target URL: ").strip()

    if not valid_tag(project_id) or not valid_dynamic_target(target_url):
        raise ValueError("Use a valid project ID and operator-approved HTTP/HTTPS origin")
    target_url = target_url.rstrip("/")

    count = int(input("Number of accounts: "))

    if not 1 <= count <= 2:
        raise ValueError(
            "Initial POC supports 1 or 2 concurrent sessions"
        )

    accounts = []

    for i in range(count):
        print(f"\nAccount {i + 1}")

        entered = input("Account (tag or login username/email): ").strip()
        role_tag = input("Role Tag: ").strip()

        account_tag, login_username = parse_account(
            entered, [a["account_tag"] for a in accounts]
        )

        if not valid_tag(role_tag):
            raise ValueError("Invalid account or role")

        if any(a["account_tag"] == account_tag for a in accounts):
            raise ValueError("Duplicate account tag")

        if login_username:
            print(f"  login username: {login_username}  (internal tag: {account_tag})")

        accounts.append({
            "account_tag": account_tag,
            "role_tag": role_tag,
            "login_username": login_username
        })

    print("\nTarget:", target_url)
    print("Project:", project_id)
    print("Concurrent sessions:", count)

    confirm = input("Start proxies? [y/N]: ").strip().lower()

    if confirm != "y":
        print("Cancelled")
        return

    manager = ProxyManager()

    try:

        sessions = []

        for account in accounts:

            session = manager.start_proxy(
                project_id=project_id,
                target_url=target_url,
                account_tag=account["account_tag"],
                role_tag=account["role_tag"],
                login_username=account["login_username"]
            )

            sessions.append(session)

        manifest = manager.config_dir / "sessions.json"

        manifest.write_text(
            json.dumps(sessions, indent=2),
            encoding="utf-8"
        )

        print("\n" + "=" * 60)
        print("ACTIVE CRAWLING SESSIONS")
        print("=" * 60)

        for session in sessions:
            print(
                f"{session['account_tag']:15} "
                f"{session['role_tag']:12} "
                f"{session['proxy_url']}"
                + (f"  login={session['login_username']}" if session.get("login_username") else "")
            )

        print("\nSession manifest:", manifest)
        print("Press Ctrl+C to stop all proxies.")

        while True:

            for item in manager.processes.values():
                if item["process"].poll() is not None:
                    raise RuntimeError(
                        "Managed proxy exited unexpectedly"
                    )

            time.sleep(2)

    except KeyboardInterrupt:
        print("\nStopping Multi-Port Proxy Manager...")

    finally:
        manager.stop_all()


if __name__ == "__main__":
    main()
