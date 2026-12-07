#!/usr/bin/env bash
# Copy registered crawl sessions into the running Artex container.
#
# Use when Artex keeps /app/data in a Docker volume (e.g. Docker Desktop on
# Windows), so it cannot read the host registry directly. Run as the normal
# user after register_sessions.py; sudo is used only to read the 0600 files.
#
#   bash manager/sync_sessions_docker.sh [session_id ...]   # default: all
set -euo pipefail

REGISTRY="${ARTEX_CRAWL_REGISTRY:-$HOME/Artex_Crawling/ARTEX/data/crawl-sessions}"
# In WSL without Docker Desktop's WSL integration, `docker` is a stub that fails:
# fall back to the Windows CLI (docker.exe) through WSL interop.
if [ -z "${DOCKER:-}" ]; then
  if docker version >/dev/null 2>&1; then DOCKER=docker
  elif docker.exe version >/dev/null 2>&1; then DOCKER=docker.exe
  # sudo resets PATH, so try Docker Desktop's Windows CLI by its full path too.
  elif "/mnt/c/Program Files/Docker/Docker/resources/bin/docker.exe" version >/dev/null 2>&1; then
    DOCKER="/mnt/c/Program Files/Docker/Docker/resources/bin/docker.exe"
  else echo "No working docker CLI (enable WSL integration in Docker Desktop, or put docker.exe on PATH)" >&2; exit 1
  fi
fi

CONTAINER="$("$DOCKER" ps -q --filter label=com.docker.compose.service=artex | head -1)"
[ -n "$CONTAINER" ] || { echo "Artex container is not running" >&2; exit 1; }

"$DOCKER" exec "$CONTAINER" sh -c \
  'mkdir -p /app/data/crawl-sessions /app/data/crawl-bindings /app/data/crawl-reservations &&
   chown root:root /app/data/crawl-sessions /app/data/crawl-bindings /app/data/crawl-reservations &&
   chmod 700 /app/data/crawl-sessions /app/data/crawl-bindings /app/data/crawl-reservations'

if [ "$#" -gt 0 ]; then
  ids=("$@")
else
  mapfile -t ids < <(sudo find "$REGISTRY" -maxdepth 1 -name '*.json' -printf '%f\n' | sed 's/\.json$//')
fi
[ "${#ids[@]}" -gt 0 ] || { echo "No registered sessions in $REGISTRY" >&2; exit 1; }

for id in "${ids[@]}"; do
  [[ "$id" =~ ^[A-Za-z0-9_-]{1,128}$ ]] || { echo "Invalid session id: $id" >&2; exit 1; }
  sudo cat "$REGISTRY/$id.json" | "$DOCKER" exec -i "$CONTAINER" sh -c \
    "umask 077 && cat > /app/data/crawl-sessions/$id.json.tmp &&
     chown root:root /app/data/crawl-sessions/$id.json.tmp &&
     chmod 600 /app/data/crawl-sessions/$id.json.tmp &&
     mv -f /app/data/crawl-sessions/$id.json.tmp /app/data/crawl-sessions/$id.json"
  echo "SYNCED: $id"
done
