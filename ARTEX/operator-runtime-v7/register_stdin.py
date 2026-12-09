"""Operator-approved registration from bounded stdin."""

import json
import os
import re
import sys

from register_sessions import (
    REGISTRY,
    validate_session,
    register_session,
)

from crawl_key_store import write_key

MAX_INPUT = 65536


def parse_batch(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_INPUT:
        raise ValueError("Registration payload too large")

    data = json.loads(raw)

    if not isinstance(data, dict):
        raise ValueError("Invalid registration payload")

    rows = data.get("registrations")

    if not isinstance(rows, list) or not 1 <= len(rows) <= 2:
        raise ValueError("Invalid registration batch")

    validated = []

    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid registration entry")

        session = row.get("session")
        key_hex = row.get("key_hex")

        if not isinstance(session, dict):
            raise ValueError("Invalid session")

        if (
            not isinstance(key_hex, str)
            or not re.fullmatch(r"[0-9a-f]{64}", key_hex)
        ):
            raise ValueError("Invalid key encoding")

        validated.append((
            validate_session(session),
            bytes.fromhex(key_hex),
        ))

    for field in ("session_id", "proxy_port", "account_tag"):
        values = [session[field] for session, _ in validated]

        if len(values) != len(set(values)):
            raise ValueError(f"Duplicate {field}")

    return validated


def publish_batch(validated):
    key_dir = REGISTRY.parent / "crawl-proof-keys"
    published = []

    try:
        for session, key in validated:
            key_path = write_key(
                key_dir,
                session["session_id"],
                key,
            )

            try:
                register_session(session)
            except BaseException:
                key_path.unlink(missing_ok=True)
                raise

            published.append((
                REGISTRY / (session["session_id"] + ".json"),
                key_path,
            ))

    except BaseException:
        for session_path, key_path in reversed(published):
            session_path.unlink(missing_ok=True)
            key_path.unlink(missing_ok=True)
        raise


def main():
    if os.geteuid() != 0:
        raise SystemExit("Operator approval required")

    os.umask(0o077)

    raw = sys.stdin.buffer.read(MAX_INPUT + 1)

    validated = parse_batch(raw)

    publish_batch(validated)

    print("===== SECURE REGISTRATION PASS =====")


if __name__ == "__main__":
    main()
