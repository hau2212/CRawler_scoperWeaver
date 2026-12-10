#!/usr/bin/env bash
# Start managed crawl proxies (V7): one tagging proxy per account, HTTP or HTTPS
# target, request proof + proxy authentication. Thin wrapper around
# manager/proxy_manager.py, which asks for Project ID, target origin and the
# accounts, validates them against the approved project (crawlscope-check) and
# writes configs/sessions/<batch>/sessions.json for register_sessions.py.
#
# Earlier versions of this script wrote configs/active_session.json and ran
# tag_proxy_v4.py directly; that config lacks session_id/proxy_port/key and
# accepted only http:// targets, so it can no longer start the V7 proxy.
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -x .venv/bin/mitmdump ]]; then
    echo "Missing .venv/bin/mitmdump: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
    exit 1
fi

if [[ -f configs/runtime-v7.env ]]; then
    # shellcheck source=configs/runtime-v7.env
    source configs/runtime-v7.env
fi

umask 077
exec .venv/bin/python manager/proxy_manager.py "$@"
