#!/usr/bin/env bash
# MythCrawl stack — cài đặt & vận hành bằng menu (Linux / macOS). Windows: dùng install.ps1 / install.cmd.
#
#   Máy mới:  curl -fsSL https://raw.githubusercontent.com/hau2212/CRawler_scoperWeaver/<nhánh>/deploy/install.sh -o install.sh && bash install.sh
#   Đã có repo: bash deploy/install.sh        (chạy thẳng 1 mục: bash deploy/install.sh 1)
set -u

REPO_URL="${MC_REPO:-https://github.com/hau2212/CRawler_scoperWeaver.git}"
BRANCH="${MC_BRANCH:-claude/zealous-feynman-pb9401}"
DEFAULT_DIR="${MC_DIR:-$HOME/mythcrawl}"

c_ok=$'\e[32m'; c_bad=$'\e[31m'; c_warn=$'\e[33m'; c_h=$'\e[36;1m'; c_0=$'\e[0m'
step() { echo; echo "${c_h}==> $*${c_0}"; }
ok()   { echo "${c_ok}✓${c_0} $*"; }
warn() { echo "${c_warn}!${c_0} $*"; }
bad()  { echo "${c_bad}✗${c_0} $*"; }
ask()  { local p="$1" d="${2:-}" a; read -r -p "$p${d:+ [$d]}: " a; echo "${a:-$d}"; }
yes()  { local a; read -r -p "$1 [Y/n]: " a; [[ -z "$a" || "$a" =~ ^[YyCc] ]]; }
rand() { (openssl rand -hex 16 2>/dev/null || head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n'); }

# ------------------------------------------------------------------ locate the repo
MARK="${XDG_CONFIG_HOME:-$HOME/.config}/mythcrawl/repo-path"
is_repo() { [[ -n "$1" && -f "$1/deploy/docker-compose.yml" && -d "$1/mythcrawl" ]]; }
remember_repo() { mkdir -p "$(dirname "$MARK")" && echo "$REPO" > "$MARK"; }
find_repo() {
  # 1) the repo this script lives in  2) the last install (remembered)  3) the current folder or one level below  4) default
  local c cands=("$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")
  [[ -f "$MARK" ]] && cands+=("$(cat "$MARK")")
  cands+=("$PWD" "$PWD"/*/ "$DEFAULT_DIR")
  for c in "${cands[@]}"; do
    if is_repo "${c%/}"; then REPO="$(cd "${c%/}" && pwd)"; return 0; fi
  done
  return 1
}
DEPLOY() { echo "$REPO/deploy"; }
dc() { (cd "$(DEPLOY)" && docker compose "$@"); }

# ------------------------------------------------------------------ prerequisites
need_git() {
  if command -v git >/dev/null; then ok "Git: $(git --version)"; return 0; fi
  bad "Chưa có Git."
  echo "  Ubuntu/Debian: sudo apt-get install -y git   ·   macOS: xcode-select --install   (hoặc brew install git)"
  return 1
}
need_docker() {
  if ! command -v docker >/dev/null; then
    bad "Chưa có Docker."
    echo "  Linux : curl -fsSL https://get.docker.com | sh   (rồi: sudo usermod -aG docker \$USER, đăng xuất/đăng nhập lại)"
    echo "  macOS : cài Docker Desktop từ https://www.docker.com/products/docker-desktop/"
    if [[ "$(uname)" == "Linux" ]] && yes "Cài Docker ngay bằng script chính thức get.docker.com (cần sudo)?"; then
      curl -fsSL https://get.docker.com | sh && sudo usermod -aG docker "$USER" && warn "Đăng xuất/đăng nhập lại rồi chạy lại mục 1."
    fi
    return 1
  fi
  if ! docker info >/dev/null 2>&1; then
    bad "Docker đã cài nhưng chưa chạy (hoặc user chưa có quyền dùng docker)."
    echo "  Linux : sudo systemctl start docker   ·   macOS: mở Docker Desktop, đợi 'Engine running'"
    return 1
  fi
  if ! docker compose version >/dev/null 2>&1; then bad "Thiếu Docker Compose v2 (docker compose)."; return 1; fi
  ok "Docker: $(docker version --format '{{.Server.Version}}') · $(docker compose version --short)"
}

get_repo() {
  if find_repo; then
    ok "Repo: $REPO"; remember_repo
    if [[ -d "$REPO/.git" ]] && yes "Cập nhật code mới nhất (git pull nhánh $BRANCH)?"; then
      (cd "$REPO" && git fetch -q origin "$BRANCH" && git checkout -q "$BRANCH" && git pull -q --ff-only origin "$BRANCH") \
        && ok "Đã cập nhật code" || warn "Không cập nhật được (sửa đổi cục bộ?) — dùng code hiện có"
    fi
    return 0
  fi
  local dir; dir="$(ask "Thư mục cài đặt" "$DEFAULT_DIR")"
  git clone -q --branch "$BRANCH" "$REPO_URL" "$dir" || { bad "Clone thất bại"; return 1; }
  REPO="$(cd "$dir" && pwd)"; ok "Đã tải code về $REPO"; remember_repo
}

# ------------------------------------------------------------------ configuration files
make_env() {
  local f; f="$(DEPLOY)/.env"
  if [[ -f "$f" ]]; then ok ".env đã có (giữ nguyên)"; return 0; fi
  step "Tạo deploy/.env"
  old_data_check || return 1
  local burp mcp lab admin
  burp="$(ask "Burp proxy listener trên máy này (host:port)" "host.docker.internal:8080")"
  mcp="$(ask "Burp MCP (host:port)" "host.docker.internal:9876")"
  admin="mc-$(rand | cut -c1-12)"
  lab=""; yes "Chạy kèm app lab (2 role) để thử trước?" && lab="lab"
  cat > "$f" <<EOF
POSTGRES_PASSWORD=$(rand)
SCOPEWEAVER_ADMIN_PASSWORD=$admin
MYTHCRAWL_MCP_TOKEN=$(rand)$(rand)
BURP_PROXY=http://$burp
BURP_MCP_URL=http://$mcp
COMPOSE_PROFILES=$lab
MC_PASS_ADMIN=
MC_PASS_USER=
EOF
  chmod 600 "$f"
  ok "Đã tạo .env — mật khẩu admin (ScopeWeaver + giao diện MythCrawl): ${c_h}$admin${c_0}"
}
VOLS=(mythcrawl-stack_pgdata mythcrawl-stack_swdata mythcrawl-stack_swskills)
old_data_check() {
  # a new .env means new passwords; data volumes from an earlier install keep the old ones -> ScopeWeaver cannot start
  docker volume inspect "${VOLS[0]}" >/dev/null 2>&1 || return 0
  warn "Máy này còn dữ liệu của lần cài trước (volume ${VOLS[0]}) — mật khẩu cũ không khớp .env mới."
  echo "  · Nếu còn file .env cũ: chép nó vào $(DEPLOY)/.env rồi chạy lại mục 1 (giữ được LLM, hội thoại)"
  echo "  · Hoặc xóa dữ liệu cũ để cài mới (mất cấu hình LLM/hội thoại trong ScopeWeaver)"
  yes "Xóa dữ liệu cũ và cài mới?" || return 1
  dc down >/dev/null 2>&1
  docker ps -aq --filter label=com.docker.compose.project=mythcrawl-stack | xargs -r docker rm -f >/dev/null
  docker volume rm "${VOLS[@]}" >/dev/null 2>&1; ok "Đã xóa dữ liệu cũ"
}
sw_log_hints() {
  if dc logs scopeweaver 2>/dev/null | grep -q "password authentication failed"; then
    bad "ScopeWeaver không vào được Postgres: mật khẩu trong .env khác mật khẩu lúc tạo dữ liệu."
    echo "  → Khôi phục .env cũ, hoặc mục 10 (xóa sạch dữ liệu) rồi mục 1"
  elif dc logs scopeweaver 2>/dev/null | grep -qi "Password is already set\|invalid credentials"; then
    bad "Mật khẩu admin ScopeWeaver đã đặt từ lần cài trước, khác SCOPEWEAVER_ADMIN_PASSWORD hiện tại."
    echo "  → Sửa SCOPEWEAVER_ADMIN_PASSWORD trong .env cho đúng mật khẩu cũ, hoặc mục 10 rồi mục 1"
  else
    echo "  → Xem log: mục 7 → scopeweaver / bootstrap"
  fi
}
make_config() {
  local f; f="$(DEPLOY)/config/config.yaml"
  if [[ -f "$f" ]]; then ok "config/config.yaml đã có (giữ nguyên; sửa trên http://localhost:8765/ui)"; return 0; fi
  if grep -q '^COMPOSE_PROFILES=lab' "$(DEPLOY)/.env"; then
    cp "$(DEPLOY)/config/config.lab.yaml" "$f"; ok "Dùng cấu hình app lab (đổi sang target thật trên /ui sau)"
  else
    local url; url="$(ask "URL ứng dụng mục tiêu" "https://app.example.com")"
    printf 'target_url: %s\nroles:\n  - label: guest\n    privilege_rank: 0\n' "$url" > "$f"
    ok "Đã tạo cấu hình tối thiểu — thêm role/tài khoản trên http://localhost:8765/ui"
  fi
}

# ------------------------------------------------------------------ build / run / checks
build_mythcrawl() {
  # Pull the ~900MB base image first: `docker pull` retries/resumes layers, a build interrupted mid-download does not
  local from i; from="$(awk '/^FROM /{print $2; exit}' "$REPO/Dockerfile")"
  step "Tải image nền $from (~900MB, lần đầu lâu; mạng rớt thì tự thử lại)"
  for i in 1 2 3 4 5; do
    docker pull "$from" && break
    warn "Tải lỗi (lần $i/5) — thử lại sau 15 giây..."; sleep 15
  done
  step "Build image MythCrawl (~2–5 phút)"
  dc build mythcrawl && return 0
  warn "Build lỗi — xóa cache build có thể đã hỏng (mạng rớt giữa chừng) rồi thử lại"
  docker builder prune -f >/dev/null
  dc build mythcrawl && return 0
  bad "Build thất bại. Kiểm tra mạng, dung lượng ổ đĩa, rồi chạy lại mục 1 — các bước đã xong được bỏ qua"; return 1
}
build_up() {
  step "Tải image (postgres, ScopeWeaver)"
  dc pull postgres scopeweaver || warn "Không tải được image — sẽ dùng bản đã có nếu có"
  if [[ "${MC_SKIP_BUILD:-0}" != "1" ]]; then
    build_mythcrawl || return 1
  fi
  step "Khởi động stack"
  dc up -d || { bad "docker compose up lỗi (xem thông báo phía trên; trùng cổng → đổi ROLE_PORTS_HOST/CONSOLE_PORT trong .env)"; return 1; }
  wait_bootstrap
}
wait_bootstrap() {
  step "Đợi cài đặt ScopeWeaver (bootstrap)"
  local i state code
  for i in $(seq 1 100); do
    state="$(dc ps -a bootstrap --format '{{.State}}' 2>/dev/null | head -1)"
    [[ "$state" == "exited" ]] && break
    sleep 3
  done
  dc logs --no-log-prefix bootstrap 2>/dev/null | grep -E "✓|✗|!|lỗi" | tail -20
  code="$(docker inspect -f '{{.State.ExitCode}}' "$(dc ps -a -q bootstrap | head -1)" 2>/dev/null || echo 1)"
  if [[ "$code" == "0" ]]; then ok "Bootstrap xong"; else bad "Bootstrap lỗi"; sw_log_hints; return 1; fi
}
host_burp_check() {
  local k v h p
  for k in BURP_PROXY BURP_MCP_URL; do
    v="$(grep -E "^$k=" "$(DEPLOY)/.env" | cut -d= -f2-)"; v="${v#*://}"; h="${v%%:*}"; p="${v##*:}"; p="${p%%/*}"
    [[ -z "$p" ]] && continue
    [[ "$h" == "host.docker.internal" ]] && h=127.0.0.1
    if (exec 3<>"/dev/tcp/$h/$p") 2>/dev/null; then ok "Trên máy này: $k ($h:$p) đang mở"
    else bad "Trên máy này: $k ($h:$p) không mở — Burp đã chạy? (proxy listener / tab MCP → Enabled)"; fi
  done
}
run_checks() {
  step "Burp trên máy này"; host_burp_check
  step "Kiểm tra kết nối từng chặng (doctor)"
  dc exec -T mythcrawl mythcrawl doctor; local d=$?
  step "Kiểm tra ScopeWeaver (LLM, MCP, skill)"
  dc exec -T mythcrawl mythcrawl sw-status; local s=$?
  step "Thử đăng nhập các role (đường thật: role → cổng → Burp → target)"
  dc exec -T mythcrawl mythcrawl check-login; local l=$?
  echo
  if [[ $d -eq 0 && $s -eq 0 && $l -eq 0 ]]; then ok "Mọi thứ sẵn sàng — chọn mục 5 để bắt đầu crawl"
  else warn "Còn mục ✗ ở trên: làm theo hướng dẫn ngay dưới dòng đó (Burp: mục 8) rồi chạy lại mục 2"; fi
}
manual_steps() {
  cat <<EOF

${c_h}Việc bạn làm tay (một lần) — script không tự làm được:${c_0}
 A. Burp Suite
   1. Proxy → Proxy settings: có listener 127.0.0.1:8080 (Docker không tới được → Bind to: All interfaces + chặn bằng firewall)
   2. Proxy → Intercept: phải là "Intercept is off"; Response interception rules: bỏ tick
   3. Extensions → BApp Store: cài "MCP Server" (PortSwigger) và "Logger++"
   4. Tab MCP: tick Enabled + "Always allow HTTP history access"
   5. Logger++: log từ Proxy, cấu hình Elasticsearch exporter như bạn đang dùng
   6. Extension tự viết có chặn request (vd JCrawl Action Intercept): tạo policy CHO QUA cho host target
   7. Chỉ khi thử app lab: Settings → Network → Connections → Hostname resolution overrides:
      host.docker.internal → 127.0.0.1
 B. ScopeWeaver (http://localhost:8787, mật khẩu trong deploy/.env: SCOPEWEAVER_ADMIN_PASSWORD)
   1. System → LLM → New → chọn GLM (hoặc model của bạn) → dán API key → Test → Save → Activate
 C. MythCrawl (http://localhost:8765/ui, cùng mật khẩu)
   1. Mục tiêu, scope, role & tài khoản → Lưu & áp dụng → Thử đăng nhập các role
EOF
}
open_urls() {
  local opener=""; command -v xdg-open >/dev/null && opener=xdg-open; command -v open >/dev/null && opener=open
  for u in http://localhost:8765/ui http://localhost:8787; do
    [[ -n "$opener" ]] && "$opener" "$u" >/dev/null 2>&1 || echo "  Mở: $u"
  done
  grep -E '^SCOPEWEAVER_ADMIN_PASSWORD=' "$(DEPLOY)/.env" | sed 's/^/  Mật khẩu đăng nhập: /;s/SCOPEWEAVER_ADMIN_PASSWORD=//'
}

# ------------------------------------------------------------------ menu actions
a_install() {
  step "1/6 Kiểm tra Git & Docker"; need_git && need_docker || return 1
  step "2/6 Tải code";               get_repo || return 1
  step "3/6 Cấu hình";               make_env && make_config || return 1
  step "4/6 Build & khởi động";      build_up || return 1
  step "5/6 Kiểm tra";               run_checks
  step "6/6 Việc làm tay";           manual_steps; open_urls
}
a_update()  { find_repo || { bad "Chưa cài — chọn mục 1"; return 1; }; get_repo && build_up; }
a_restart() { find_repo && dc down && dc up -d && wait_bootstrap; }
a_stop()    { find_repo && dc down && ok "Đã dừng (dữ liệu giữ nguyên)"; }
a_crawl() {
  find_repo || return 1
  step "Kiểm tra trước khi crawl"
  dc exec -T mythcrawl mythcrawl sw-status || { warn "ScopeWeaver chưa sẵn sàng — sửa theo hướng dẫn trên"; return 1; }
  dc exec -T mythcrawl mythcrawl check-login || { yes "Có role đăng nhập lỗi. Vẫn bắt đầu crawl với các role còn lại?" || return 1; }
  local note; note="$(ask "Ghi chú thêm cho agent (Enter để bỏ qua)" "")"
  dc exec -T mythcrawl mythcrawl sw-crawl --note "$note" || return 1
  echo "  Mở http://localhost:8787 → Chat → hội thoại 'MythCrawl · …' để theo dõi và DUYỆT request ghi."
  echo "  Báo cáo: http://localhost:8765/ui → Kết quả gần đây → Tải Excel (sau khi agent gọi get_report)"
}
a_reset() {
  find_repo || return 1
  warn "Xóa toàn bộ dữ liệu ScopeWeaver (LLM, skill, hội thoại) và cấu hình console. Giữ config/ và output/run-*."
  yes "Chắc chắn?" || return 0
  dc down -v && rm -rf "$(DEPLOY)/output/console" && ok "Đã xóa — chọn mục 1 để cài lại"
}
a_logs() { find_repo && dc ps -a && dc logs --tail 40 "$(ask "Service (mythcrawl/scopeweaver/bootstrap/burp-bridge)" "mythcrawl")"; }

menu() {
  cat <<EOF

${c_h}MythCrawl — cài đặt & vận hành${c_0}   (repo: ${REPO:-chưa có})
  1. Cài đặt đầy đủ (Git/Docker → tải code → .env + config → build → chạy → kiểm tra)
  2. Kiểm tra & chẩn đoán (doctor, ScopeWeaver, thử đăng nhập) — kèm hướng dẫn sửa
  3. Cập nhật (code mới → build → chạy lại)
  4. Khởi động lại stack
  5. Bắt đầu crawl (tạo hội thoại với agent trong ScopeWeaver)
  6. Mở giao diện (MythCrawl /ui + ScopeWeaver)
  7. Xem log một service
  8. Việc phải làm tay (Burp, GLM, tài khoản)
  9. Dừng stack           10. Xóa sạch dữ liệu
  0. Thoát
EOF
}
run_choice() {
  case "$1" in
    1) a_install ;; 2) find_repo && run_checks ;; 3) a_update ;; 4) a_restart ;; 5) a_crawl ;;
    6) find_repo && open_urls ;; 7) a_logs ;; 8) manual_steps ;; 9) a_stop ;; 10) a_reset ;;
    0|q) exit 0 ;; *) warn "Không có mục $1" ;;
  esac
}

find_repo || true
if [[ $# -gt 0 ]]; then run_choice "$1"; exit $?; fi
while true; do menu; run_choice "$(ask "Chọn" "1")"; done
