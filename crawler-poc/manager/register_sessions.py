import json
import os
import re
import http.client
import sys
from pathlib import Path
from crawl_key_store import read_key, write_key
from project_policy import validate_project_target
from target_validation import valid_dynamic_target

REGISTRY = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "crawl-sessions"
)

IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{1,128}$")



def valid_lab_target(value):
    # Explicit local lab origins only; exclude other services and HTTPS.
    return isinstance(value, str) and re.fullmatch(
        r"http://host\.docker\.internal:(5000|51[0-9]{2})/?", value
    ) is not None


def verify_proxy_identity(session):
    conn = http.client.HTTPConnection(
        "127.0.0.1",
        session["proxy_port"],
        timeout=3,
    )

    try:
        conn.request(
            "GET",
            "http://artex-session.invalid/identity",
            headers={"Host": "artex-session.invalid"},
        )

        response = conn.getresponse()
        body = response.read(16385)

        if response.status != 200:
            raise ValueError("Proxy identity check rejected")

        if len(body) > 16384:
            raise ValueError("Proxy identity response too large")

        identity = json.loads(body)

        for key in (
            "session_id",
            "project_id",
            "account_tag",
            "role_tag",
            "target_url",
            "proxy_port",
            "proxy_url",
            "pid",
        ):
            if identity.get(key) != session[key]:
                raise ValueError(
                    f"Proxy identity mismatch: {key}"
                )

    finally:
        conn.close()


def validate_session(session):
    for key in (
        "session_id",
        "project_id",
        "account_tag",
        "role_tag",
    ):
        value = session.get(key)

        if not isinstance(value, str):
            raise ValueError(f"Invalid {key}")

        if not IDENTIFIER.fullmatch(value):
            raise ValueError(f"Invalid {key}")

    port = session.get("proxy_port")

    if type(port) is not int or not 8081 <= port <= 8180:
        raise ValueError("Invalid proxy port")

    expected = f"http://host.docker.internal:{port}"

    if session.get("proxy_url") != expected:
        raise ValueError("Proxy URL mismatch")

    if not valid_dynamic_target(session.get("target_url")):
        raise ValueError("Invalid canonical HTTP/HTTPS target")

    pid = session.get("pid")

    if type(pid) is not int or pid <= 0:
        raise ValueError("Invalid proxy PID")

    validate_project_target(
        session["project_id"],
        session["target_url"],
    )

    os.kill(pid, 0)

    verify_proxy_identity(session)

    return {
        key: session[key]
        for key in (
            "session_id",
            "project_id",
            "account_tag",
            "role_tag",
            "proxy_port",
            "proxy_url",
            "target_url",
            "pid",
        )
    }


def register_session(session):
    path = REGISTRY / (session["session_id"] + ".json")

    payload = json.dumps(
        session, indent=2
    ).encode()

    # Do not overwrite existing registration.
    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    try:
        with os.fdopen(fd, "wb") as file:
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())

    except Exception:
        path.unlink(missing_ok=True)
        raise

    print(
        "REGISTERED:",
        session["session_id"],
        session["account_tag"],
        session["role_tag"],
        session["proxy_port"],
    )


def main():
    if len(sys.argv) != 2:
        raise SystemExit(
            "Usage: register_sessions.py <manifest>"
        )

    if os.geteuid() != 0:
        raise SystemExit("Operator sudo required")

    manifest = Path(sys.argv[1]).resolve(strict=True)
    # Only accept the operator-created batch under this manager runtime.
    config_root = (Path(__file__).resolve().parent.parent / "configs" / "sessions").resolve()
    if manifest.name != "sessions.json" or manifest.parent.parent != config_root:
        raise ValueError("manifest outside managed session directory")

    data = json.loads(manifest.read_text())

    sessions = (
        data if isinstance(data, list)
        else data.get("sessions", [])
    )

    if isinstance(sessions, dict):
        sessions = list(sessions.values())

    if not sessions:
        raise SystemExit("No sessions found")

    validated = [
        validate_session(s) for s in sessions
    ]

    for key in (
        "session_id",
        "proxy_port",
        "account_tag",
    ):
        values = [s[key] for s in validated]

        if len(values) != len(set(values)):
            raise ValueError(f"Duplicate {key}")

    # Preflight every key before publishing any registrations.
    keys = [read_key(manifest.parent, s["session_id"]) for s in validated]
    key_dir = REGISTRY.parent / "crawl-proof-keys"
    key_dir.mkdir(mode=0o700, exist_ok=True)
    for session, key in zip(validated, keys):
        key_path = write_key(key_dir, session["session_id"], key)
        try:
            register_session(session)
        except BaseException:
            key_path.unlink(missing_ok=True)
            raise

    print("PASS: Session registration completed")


if __name__ == "__main__":
    main()
