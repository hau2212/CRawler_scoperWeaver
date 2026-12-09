#!/usr/bin/env bash

set -euo pipefail

cd "$(dirname "$0")"
source .venv/bin/activate

mkdir -p configs
umask 077

echo "========================================"
echo "    ARTEX CRAWLING SESSION SETUP"
echo "========================================"

read -rp "Project ID: " PROJECT_ID
read -rp "Target URL: " TARGET_URL
read -rp "Account Tag: " ACCOUNT_TAG
read -rp "Role Tag: " ROLE_TAG

export PROJECT_ID TARGET_URL ACCOUNT_TAG ROLE_TAG

python - <<'PY'
import os
import json
from pathlib import Path
from urllib.parse import urlsplit

config = {
    "project_id": os.environ["PROJECT_ID"].strip(),
    "target_url": os.environ["TARGET_URL"].strip(),
    "account_tag": os.environ["ACCOUNT_TAG"].strip(),
    "role_tag": os.environ["ROLE_TAG"].strip()
}

if not all(config.values()):
    raise SystemExit("All fields are required")

target = urlsplit(config["target_url"])

if (
    target.scheme != "http"
    or not target.hostname
    or target.username is not None
    or target.password is not None
    or target.path not in ("", "/")
    or target.query
    or target.fragment
):
    raise SystemExit("Invalid HTTP target origin")

for key in ("account_tag", "role_tag"):
    value = config[key]

    if not value.isascii() or any(
        ord(c) < 33 or ord(c) > 126 for c in value
    ):
        raise SystemExit(f"Invalid {key}")

path = Path("configs/active_session.json")
path.write_text(
    json.dumps(config, indent=2),
    encoding="utf-8"
)

print("\nSession configuration saved")
print(json.dumps(config, indent=2))
PY

echo
read -rp "Start tagging proxy? [y/N]: " CONFIRM

case "$CONFIRM" in
    y|Y|yes|YES)
        export CRAWL_CONFIG=configs/active_session.json

        exec mitmdump \
          --mode upstream:http://127.0.0.1:8788 \
          --listen-host 127.0.0.1 \
          --listen-port 8081 \
          --set connection_strategy=lazy \
          -s proxy/tag_proxy_v4.py
        ;;
    *)
        echo "Cancelled."
        ;;
esac
