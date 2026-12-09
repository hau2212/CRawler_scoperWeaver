"""Export a managed registration batch through stdout."""

import json
import sys
from pathlib import Path

from crawl_key_store import read_key

MAX_MANIFEST = 65536


def main():
    if len(sys.argv) != 2:
        raise SystemExit(
            "Usage: export_registration.py <manifest>"
        )

    manifest = Path(sys.argv[1]).resolve(strict=True)

    root = (
        Path(__file__).resolve().parent.parent
        / "configs"
        / "sessions"
    ).resolve()

    if (
        manifest.name != "sessions.json"
        or manifest.parent.parent != root
    ):
        raise ValueError("Invalid manifest location")

    with manifest.open("rb") as source:
        raw = source.read(MAX_MANIFEST + 1)

    if len(raw) > MAX_MANIFEST:
        raise ValueError("Manifest too large")

    data = json.loads(raw)

    sessions = (
        data if isinstance(data, list)
        else data.get("sessions", [])
    )

    if isinstance(sessions, dict):
        sessions = list(sessions.values())

    if not isinstance(sessions, list) or not 1 <= len(sessions) <= 2:
        raise ValueError("Invalid session batch")

    result = []

    for session in sessions:
        key = read_key(
            manifest.parent,
            session["session_id"],
        )

        result.append({
            "session": session,
            "key_hex": key.hex(),
        })

    json.dump({"registrations": result}, sys.stdout)


if __name__ == "__main__":
    main()
