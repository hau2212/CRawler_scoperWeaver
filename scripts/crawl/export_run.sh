#!/bin/bash
# Xuất kết quả run mới nhất của project ra file .tar.gz (không kèm mật khẩu/token):
#   bash scripts/crawl/export_run.sh <PROJECT_ID> <tên-file> [thư-mục-lưu]
set -e
PRJ=${1:?Cách dùng: export_run.sh <PROJECT_ID> <tên> [thư-mục-lưu]}
NAME=${2:?Cách dùng: export_run.sh <PROJECT_ID> <tên> [thư-mục-lưu]}
DEST=${3:-$HOME/crawl-results}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
DC=(docker compose -p artex -f "$REPO/docker-compose.yml" -f "$REPO/windows/compose.windows.yml")
BASE=/app/data/exec-home/crawl
RUN=$("${DC[@]}" exec -T -u 0 artex sh -c "ls -dt $BASE/${PRJ}-* 2>/dev/null | head -1")
[ -n "$RUN" ] || { echo "Không thấy run nào của $PRJ trong $BASE"; exit 1; }
echo "RUN mới nhất: $RUN"
mkdir -p "$DEST"
OUTF="$DEST/${NAME}-run-$(date +%m%d-%H%M).tar.gz"
# auth.json, auth.json.session.json, req/, bodies/ chứa mật khẩu và token: không xuất
"${DC[@]}" exec -T -u 0 artex tar -C "$(dirname "$RUN")" \
  --exclude=auth.json --exclude=auth.json.session.json \
  --exclude=req --exclude=bodies --exclude=tmp \
  -cf - "$(basename "$RUN")" | gzip > "$OUTF"
if tar -tzf "$OUTF" | grep -E '(^|/)auth\.json(\.session\.json)?$|/(req|bodies)/'; then
  echo "CÓ FILE NHẠY CẢM LỌT VÀO -> đã xóa file xuất, đừng gửi"; rm -f "$OUTF"; exit 1
fi
echo "OK: $OUTF"; ls -lh "$OUTF"
