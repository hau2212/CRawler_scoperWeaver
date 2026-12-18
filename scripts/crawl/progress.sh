#!/bin/bash
# Tiến độ crawl của project: bash scripts/crawl/progress.sh <PROJECT_ID> [--assets]
set -e
PRJ=${1:?Cách dùng: progress.sh <PROJECT_ID> [--assets]}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
DC=(docker compose -p artex -f "$REPO/docker-compose.yml" -f "$REPO/windows/compose.windows.yml")
"${DC[@]}" exec -T -u 0 artex python3 - /app/data/exec-home/crawl "$PRJ" "${@:2}" < "$REPO/scripts/crawl/progress.py"
