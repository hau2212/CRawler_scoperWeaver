# MythCrawl stack — cài đặt & vận hành bằng menu (Windows 10/11, PowerShell 5.1+).
#
#   Đã có repo : bấm đúp deploy\install.cmd   (hoặc: powershell -ExecutionPolicy Bypass -File deploy\install.ps1 [số mục])
#   Máy mới    : mở PowerShell, dán 2 dòng:
#     iwr https://raw.githubusercontent.com/hau2212/CRawler_scoperWeaver/claude/zealous-feynman-pb9401/deploy/install.ps1 -OutFile $env:TEMP\mc-install.ps1
#     powershell -NoProfile -ExecutionPolicy Bypass -File $env:TEMP\mc-install.ps1
param([string]$Choice = "")

$ErrorActionPreference = "Continue"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

$RepoSlug = if ($env:MC_REPO_SLUG) { $env:MC_REPO_SLUG } else { "hau2212/CRawler_scoperWeaver" }
$Branch = if ($env:MC_BRANCH) { $env:MC_BRANCH } else { "claude/zealous-feynman-pb9401" }
$DefaultDir = if ($env:MC_DIR) { $env:MC_DIR } else { Join-Path $env:USERPROFILE "mythcrawl" }
$script:Repo = $null

function Step($m) { Write-Host ""; Write-Host "==> $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "[OK] $m" -ForegroundColor Green }
function Warn($m) { Write-Host "[!]  $m" -ForegroundColor Yellow }
function Bad($m)  { Write-Host "[X]  $m" -ForegroundColor Red }
function Ask($p, $d = "") {
    $s = if ($d) { "$p [$d]" } else { $p }
    $a = Read-Host $s
    if ([string]::IsNullOrWhiteSpace($a)) { return $d } else { return $a.Trim() }
}
function Yes($p) { $a = Read-Host "$p [Y/n]"; return ([string]::IsNullOrWhiteSpace($a) -or $a -match '^[YyCc]') }
function Rand() { return [guid]::NewGuid().ToString("N") }
function Write-NoBom($path, $text) { [IO.File]::WriteAllText($path, $text, (New-Object Text.UTF8Encoding($false))) }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function Has($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

# ------------------------------------------------------------------ locate the repo
$MarkFile = Join-Path $env:LOCALAPPDATA "mythcrawl\repo-path.txt"
function Is-Repo($d) { return ($d -and (Test-Path (Join-Path $d "deploy\docker-compose.yml")) -and (Test-Path (Join-Path $d "mythcrawl"))) }
function Remember-Repo {
    New-Item -ItemType Directory -Force (Split-Path $MarkFile) | Out-Null
    Write-NoBom $MarkFile $script:Repo
}
function Find-Repo {
    # 1) the repo this script lives in  2) the last install (remembered)  3) the current folder or one level below  4) default
    $cands = @()
    if ($PSScriptRoot) { $cands += (Join-Path $PSScriptRoot "..") }
    if (Test-Path $MarkFile) { $cands += (Get-Content $MarkFile -Raw).Trim() }
    $here = (Get-Location).Path
    $cands += $here
    $cands += (Get-ChildItem -Directory $here -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    $cands += $DefaultDir
    foreach ($c in $cands) {
        if (Is-Repo $c) { $script:Repo = (Resolve-Path $c).Path; return $true }
    }
    return $false
}
function Deploy-Dir { return (Join-Path $script:Repo "deploy") }
function Dc {
    # docker compose in deploy\; output goes to the screen, exit code to $script:rc
    Push-Location (Deploy-Dir)
    & docker compose @args | Out-Host
    $script:rc = $LASTEXITCODE
    Pop-Location
    return ($script:rc -eq 0)
}
function Dc-Out {
    Push-Location (Deploy-Dir)
    $o = & docker compose @args 2>$null
    Pop-Location
    return $o
}

# ------------------------------------------------------------------ prerequisites
function Winget-Install($id, $name) {
    if (-not (Has "winget")) {
        Bad "Không có winget để tự cài $name."; return $false
    }
    Write-Host "  Đang cài $name bằng winget (có thể hiện hộp thoại quyền Administrator — bấm Yes)..."
    & winget install -e --id $id --accept-package-agreements --accept-source-agreements | Out-Host
    Refresh-Path
    return $true
}

function Need-Docker {
    if (-not (Has "docker")) {
        Bad "Chưa có Docker Desktop."
        if (Yes "Tự cài Docker Desktop ngay (winget, ~600MB)?") {
            if (Winget-Install "Docker.DockerDesktop" "Docker Desktop") {
                Warn "Docker Desktop vừa được cài. Windows thường cần KHỞI ĐỘNG LẠI máy (và bật WSL2) trước lần chạy đầu."
                Write-Host "  1. Khởi động lại máy"
                Write-Host "  2. Mở Docker Desktop, chấp nhận điều khoản, đợi góc dưới hiện 'Engine running'"
                Write-Host "     (nếu báo thiếu WSL: mở PowerShell Administrator, chạy: wsl --install  rồi khởi động lại)"
                Write-Host "  3. Chạy lại script này, chọn mục 1 (các bước đã xong sẽ được bỏ qua)"
            }
        } else {
            Write-Host "  Tải tay: https://www.docker.com/products/docker-desktop/  → cài → khởi động lại máy → chạy lại script"
        }
        return $false
    }
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        $exe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
        if (Test-Path $exe) {
            Write-Host "  Docker chưa chạy — đang mở Docker Desktop và đợi engine (tối đa 3 phút)..."
            Start-Process $exe | Out-Null
            for ($i = 0; $i -lt 90; $i++) {
                Start-Sleep -Seconds 2
                & docker info *> $null
                if ($LASTEXITCODE -eq 0) { break }
            }
        }
        & docker info *> $null
        if ($LASTEXITCODE -ne 0) {
            Bad "Docker Desktop chưa chạy được."
            Write-Host "  1. Mở Docker Desktop bằng tay, đợi 'Engine running' (lần đầu phải chấp nhận điều khoản)"
            Write-Host "  2. Báo lỗi WSL: PowerShell Administrator → wsl --update (hoặc wsl --install) → khởi động lại"
            Write-Host "  3. Chạy lại script"
            return $false
        }
    }
    & docker compose version *> $null
    if ($LASTEXITCODE -ne 0) { Bad "Thiếu 'docker compose' — cập nhật Docker Desktop."; return $false }
    Ok ("Docker: " + (& docker version --format "{{.Server.Version}}") + " · compose " + (& docker compose version --short))
    return $true
}

function Get-Code {
    if (Find-Repo) {
        Ok "Repo: $($script:Repo)"; Remember-Repo
        if ((Test-Path (Join-Path $script:Repo ".git")) -and (Has "git")) {
            if (Yes "Cập nhật code mới nhất (git pull nhánh $Branch)?") {
                Push-Location $script:Repo
                & git fetch -q origin $Branch; & git checkout -q $Branch; & git pull -q --ff-only origin $Branch
                if ($LASTEXITCODE -eq 0) { Ok "Đã cập nhật code" } else { Warn "Không cập nhật được (có sửa đổi cục bộ?) — dùng code hiện có" }
                Pop-Location
            }
        } elseif (-not (Test-Path (Join-Path $script:Repo ".git"))) {
            if (Yes "Code tải dạng zip — tải lại bản mới nhất (giữ .env, config, output)?") { Download-Zip $script:Repo | Out-Null }
        }
        return $true
    }
    $dir = Ask "Thư mục cài đặt" $DefaultDir
    if ((-not (Has "git")) -and (Yes "Chưa có Git. Cài Git (khuyên dùng, để cập nhật dễ)? Chọn n = tải zip")) {
        Winget-Install "Git.Git" "Git" | Out-Null
    }
    if (Has "git") {
        & git clone -q --branch $Branch "https://github.com/$RepoSlug.git" $dir
        if ($LASTEXITCODE -ne 0) { Bad "git clone thất bại (mạng? thư mục đã tồn tại?)"; return $false }
    } elseif (-not (Download-Zip $dir)) { return $false }
    $script:Repo = (Resolve-Path $dir).Path
    Ok "Đã tải code về $($script:Repo)"; Remember-Repo
    return $true
}

function Download-Zip($dir) {
    $zip = Join-Path $env:TEMP "mythcrawl-src.zip"
    $tmp = Join-Path $env:TEMP ("mythcrawl-src-" + (Rand))
    $url = "https://github.com/$RepoSlug/archive/refs/heads/$Branch.zip"
    Write-Host "  Tải $url"
    try { Invoke-WebRequest -UseBasicParsing $url -OutFile $zip } catch { Bad "Tải zip lỗi: $_"; return $false }
    Expand-Archive -Force $zip $tmp
    $src = Get-ChildItem $tmp | Select-Object -First 1
    New-Item -ItemType Directory -Force $dir | Out-Null
    # keep local secrets/config/output when refreshing
    robocopy $src.FullName $dir /E /NFL /NDL /NJH /NJS /NP /XF .env config.yaml /XD output | Out-Null
    Remove-Item -Recurse -Force $tmp, $zip -ErrorAction SilentlyContinue
    return $true
}

# ------------------------------------------------------------------ configuration files
function Make-Env {
    $f = Join-Path (Deploy-Dir) ".env"
    if (Test-Path $f) { Ok ".env đã có (giữ nguyên)"; return $true }
    Step "Tạo deploy\.env"
    if (-not (Old-Data-Check)) { return $false }
    $burp = Ask "Burp proxy listener (host:port; host.docker.internal = máy này nhìn từ Docker)" "host.docker.internal:8080"
    $mcp = Ask "Burp MCP (host:port)" "host.docker.internal:9876"
    $lab = ""
    if (Yes "Chạy kèm app lab (2 role) để thử trước?") { $lab = "lab" }
    $admin = "mc-" + (Rand).Substring(0, 12)
    $text = @"
POSTGRES_PASSWORD=$(Rand)
SCOPEWEAVER_ADMIN_PASSWORD=$admin
MYTHCRAWL_MCP_TOKEN=$(Rand)$(Rand)
BURP_PROXY=http://$burp
BURP_MCP_URL=http://$mcp
COMPOSE_PROFILES=$lab
MC_PASS_ADMIN=
MC_PASS_USER=
"@
    Write-NoBom $f ($text -replace "`r`n", "`n")
    Ok ".env đã tạo — mật khẩu admin (ScopeWeaver + giao diện MythCrawl): $admin"
    return $true
}
$Vols = @("mythcrawl-stack_pgdata", "mythcrawl-stack_swdata", "mythcrawl-stack_swskills")
function Old-Data-Check {
    # a new .env means new passwords; data volumes from an earlier install keep the old ones -> ScopeWeaver cannot start
    & docker volume inspect $Vols[0] *> $null
    if ($LASTEXITCODE -ne 0) { return $true }
    Warn "Máy này còn dữ liệu của lần cài trước (volume $($Vols[0])) — mật khẩu cũ không khớp .env mới."
    Write-Host "  · Nếu còn file .env cũ: chép nó vào $(Deploy-Dir)\.env rồi chạy lại mục 1 (giữ được LLM, hội thoại)"
    Write-Host "  · Hoặc xóa dữ liệu cũ để cài mới (mất cấu hình LLM/hội thoại trong ScopeWeaver)"
    if (-not (Yes "Xóa dữ liệu cũ và cài mới?")) { return $false }
    Dc down | Out-Null
    $ids = & docker ps -aq --filter "label=com.docker.compose.project=mythcrawl-stack"
    if ($ids) { & docker rm -f $ids *> $null }
    & docker volume rm $Vols *> $null
    Ok "Đã xóa dữ liệu cũ"
    return $true
}
function Sw-Log-Hints {
    $logs = (Dc-Out logs scopeweaver) -join "`n"
    if ($logs -match "password authentication failed") {
        Bad "ScopeWeaver không vào được Postgres: mật khẩu trong .env khác mật khẩu lúc tạo dữ liệu."
        Write-Host "  → Khôi phục .env cũ, hoặc mục 10 (xóa sạch dữ liệu) rồi mục 1"
    } elseif ($logs -match "Password is already set|invalid credentials") {
        Bad "Mật khẩu admin ScopeWeaver đã đặt từ lần cài trước, khác SCOPEWEAVER_ADMIN_PASSWORD hiện tại."
        Write-Host "  → Sửa SCOPEWEAVER_ADMIN_PASSWORD trong .env cho đúng mật khẩu cũ, hoặc mục 10 rồi mục 1"
    } else {
        Write-Host "  → Xem log: mục 7 → scopeweaver / bootstrap"
    }
}
function Make-Config {
    $f = Join-Path (Deploy-Dir) "config\config.yaml"
    if (Test-Path $f) { Ok "config\config.yaml đã có (giữ nguyên; sửa trên http://localhost:8765/ui)"; return $true }
    $envText = Get-Content (Join-Path (Deploy-Dir) ".env") -Raw
    if ($envText -match "(?m)^COMPOSE_PROFILES=lab") {
        Copy-Item (Join-Path (Deploy-Dir) "config\config.lab.yaml") $f
        Ok "Dùng cấu hình app lab (đổi sang target thật trên /ui sau)"
    } else {
        $url = Ask "URL ứng dụng mục tiêu" "https://app.example.com"
        Write-NoBom $f "target_url: $url`nroles:`n  - label: guest`n    privilege_rank: 0`n"
        Ok "Đã tạo cấu hình tối thiểu — thêm role/tài khoản trên http://localhost:8765/ui"
    }
    return $true
}

# ------------------------------------------------------------------ build / run / checks
function Test-Port($port, $hostName = "127.0.0.1") {
    $c = New-Object Net.Sockets.TcpClient
    try { $ar = $c.BeginConnect($hostName, $port, $null, $null); return ($ar.AsyncWaitHandle.WaitOne(800) -and $c.Connected) }
    catch { return $false } finally { $c.Close() }
}
function Check-Ports {
    if (Dc-Out ps -q mythcrawl) { return $true }          # our own stack already holds them
    $busy = @()
    foreach ($p in @(8765, 8787) + (18081..18085)) { if (Test-Port $p) { $busy += $p } }
    if ($busy.Count -gt 0) {
        Warn ("Cổng đang bị chiếm: " + ($busy -join ", "))
        Write-Host "  Sửa trong deploy\.env: CONSOLE_PORT=... (thay 8765) / ROLE_PORTS_HOST=28081-28085 (thay 18081-18085)"
        Write-Host "  Xem chương trình giữ cổng: netstat -ano | findstr :<cổng>"
        return (Yes "Vẫn tiếp tục?")
    }
    return $true
}
function Build-MythCrawl {
    # Pull the ~900MB base image first: `docker pull` retries/resumes layers, a build interrupted mid-download does not
    $from = (Get-Content (Join-Path $script:Repo "Dockerfile") | Where-Object { $_ -match "^FROM " } | Select-Object -First 1) -replace "^FROM\s+", ""
    Step "Tải image nền $from (~900MB, lần đầu lâu; mạng rớt thì tự thử lại)"
    for ($i = 1; $i -le 5; $i++) {
        & docker pull $from | Out-Host
        if ($LASTEXITCODE -eq 0) { break }
        Warn "Tải lỗi (lần $i/5) — thử lại sau 15 giây..."; Start-Sleep -Seconds 15
    }
    Step "Build image MythCrawl (~2–5 phút)"
    for ($i = 1; $i -le 2; $i++) {
        if (Dc build mythcrawl) { return $true }
        if ($i -eq 1) { Warn "Build lỗi — xóa cache build có thể đã hỏng (mạng rớt giữa chừng) rồi thử lại"; & docker builder prune -f | Out-Null }
    }
    Bad "Build thất bại. Kiểm tra mạng, ổ đĩa trống (Docker Desktop → Settings → Resources), rồi chạy lại mục 1 — các bước đã xong được bỏ qua"
    return $false
}
function Build-Up {
    if (-not (Check-Ports)) { return $false }
    Step "Tải image (postgres, ScopeWeaver)"
    if (-not (Dc pull postgres scopeweaver)) { Warn "Không tải được image — dùng bản đã có nếu có" }
    if ($env:MC_SKIP_BUILD -ne "1") {
        if (-not (Build-MythCrawl)) { return $false }
    }
    Step "Khởi động stack"
    if (-not (Dc up -d)) { Bad "docker compose up lỗi — xem thông báo phía trên (trùng cổng → sửa deploy\.env)"; return $false }
    return (Wait-Bootstrap)
}
function Wait-Bootstrap {
    Step "Đợi cài đặt ScopeWeaver (bootstrap)"
    for ($i = 0; $i -lt 100; $i++) {
        $state = Dc-Out ps -a bootstrap --format "{{.State}}" | Select-Object -First 1
        if ($state -eq "exited") { break }
        Start-Sleep -Seconds 3
    }
    Dc-Out logs --no-log-prefix bootstrap | Where-Object { $_ -match "✓|✗|!|lỗi" } | Select-Object -Last 20 | ForEach-Object { Write-Host $_ }
    $id = Dc-Out ps -a -q bootstrap | Select-Object -First 1
    $code = if ($id) { & docker inspect -f "{{.State.ExitCode}}" $id } else { "1" }
    if ($code -eq "0") { Ok "Bootstrap xong"; return $true }
    Bad "Bootstrap lỗi"; Sw-Log-Hints; return $false
}
function Host-Burp-Check {
    $envText = Get-Content (Join-Path (Deploy-Dir) ".env") -Raw
    foreach ($k in @("BURP_PROXY", "BURP_MCP_URL")) {
        if ($envText -match "(?m)^$k=https?://([^:/\r\n]+):(\d+)") {
            $h = $Matches[1]; $p = [int]$Matches[2]
            $probe = if ($h -eq "host.docker.internal") { "127.0.0.1" } else { $h }
            if (Test-Port $p $probe) { Ok "Trên máy này: $k ($probe`:$p) đang mở" }
            else { Bad "Trên máy này: $k ($probe`:$p) không mở — Burp đã chạy? $(if ($k -eq 'BURP_MCP_URL') {'Tab MCP → Enabled'} else {'Proxy → Proxy settings → listener'})" }
        }
    }
}
function Run-Checks {
    Step "Burp trên máy này"
    Host-Burp-Check
    Step "Kiểm tra kết nối từng chặng (doctor)"
    Dc exec -T mythcrawl mythcrawl doctor | Out-Null; $d = $script:rc
    Step "Kiểm tra ScopeWeaver (LLM, MCP, skill)"
    Dc exec -T mythcrawl mythcrawl sw-status | Out-Null; $s = $script:rc
    Step "Thử đăng nhập các role (đường thật: role → cổng → Burp → target)"
    Dc exec -T mythcrawl mythcrawl check-login | Out-Null; $l = $script:rc
    Write-Host ""
    if ($d -eq 0 -and $s -eq 0 -and $l -eq 0) { Ok "Mọi thứ sẵn sàng — chọn mục 5 để bắt đầu crawl" }
    else { Warn "Còn mục ✗ ở trên: làm theo hướng dẫn ngay dưới dòng đó (Burp: mục 8) rồi chạy lại mục 2" }
}
function Manual-Steps {
    $t = @"

Việc bạn làm tay (một lần) — script không tự làm được:
 A. Burp Suite
   1. Proxy → Proxy settings: có listener 127.0.0.1:8080
   2. Proxy → Intercept: phải là "Intercept is off"; Response interception rules: bỏ tick
   3. Extensions → BApp Store: cài "MCP Server" (PortSwigger) và "Logger++"
   4. Tab MCP: tick Enabled + "Always allow HTTP history access"
   5. Logger++: log từ Proxy, cấu hình Elasticsearch exporter như bạn đang dùng
   6. Extension tự viết có chặn request (vd JCrawl Action Intercept): tạo policy CHO QUA (ALLOW) cho host target
   7. Chỉ khi thử app lab: Settings → Network → Connections → Hostname resolution overrides:
      host.docker.internal → 127.0.0.1
 B. ScopeWeaver (http://localhost:8787, mật khẩu = SCOPEWEAVER_ADMIN_PASSWORD trong deploy\.env)
   1. System → LLM → New → chọn GLM (hoặc model của bạn) → dán API key → Test → Save → Activate
 C. MythCrawl (http://localhost:8765/ui, cùng mật khẩu)
   1. Mục tiêu, scope, role & tài khoản → Lưu & áp dụng → Thử đăng nhập các role
"@
    Write-Host $t -ForegroundColor Gray
}
function Open-Urls {
    Start-Process "http://localhost:8765/ui"; Start-Process "http://localhost:8787"
    $line = Get-Content (Join-Path (Deploy-Dir) ".env") | Where-Object { $_ -match "^SCOPEWEAVER_ADMIN_PASSWORD=" }
    if ($line) { Write-Host ("  Mật khẩu đăng nhập: " + ($line -replace "^SCOPEWEAVER_ADMIN_PASSWORD=", "")) -ForegroundColor Cyan }
}

# ------------------------------------------------------------------ menu actions
function Need-Repo { if (Find-Repo) { return $true }; Bad "Chưa cài — chọn mục 1"; return $false }
function A-Install {
    Step "1/6 Kiểm tra Docker";   if (-not (Need-Docker)) { return }
    Step "2/6 Tải code";           if (-not (Get-Code)) { return }
    Step "3/6 Cấu hình";           if (-not ((Make-Env) -and (Make-Config))) { return }
    Step "4/6 Build & khởi động";  if (-not (Build-Up)) { return }
    Step "5/6 Kiểm tra";           Run-Checks
    Step "6/6 Việc làm tay";       Manual-Steps; Open-Urls
}
function A-Crawl {
    if (-not (Need-Repo)) { return }
    Step "Kiểm tra trước khi crawl"
    Dc exec -T mythcrawl mythcrawl sw-status | Out-Null
    if ($script:rc -ne 0) { Warn "ScopeWeaver chưa sẵn sàng — sửa theo hướng dẫn trên"; return }
    Dc exec -T mythcrawl mythcrawl check-login | Out-Null
    if ($script:rc -ne 0 -and -not (Yes "Có role đăng nhập lỗi. Vẫn crawl với các role còn lại?")) { return }
    $note = Ask "Ghi chú thêm cho agent (Enter để bỏ qua)" ""
    # PowerShell 5.1 drops empty native arguments, so pass --note only when there is one
    $crawlArgs = @("exec", "-T", "mythcrawl", "mythcrawl", "sw-crawl")
    if ($note) { $crawlArgs += @("--note", ($note -replace '"', "'")) }
    Dc @crawlArgs | Out-Null
    if ($script:rc -ne 0) { return }
    Write-Host "  Mở http://localhost:8787 → Chat → hội thoại 'MythCrawl · …' để theo dõi và DUYỆT request ghi."
    Write-Host "  Báo cáo: http://localhost:8765/ui → Kết quả gần đây → Tải Excel"
    Start-Process "http://localhost:8787"
}
function A-Reset {
    if (-not (Need-Repo)) { return }
    Warn "Xóa toàn bộ dữ liệu ScopeWeaver (LLM, skill, hội thoại) và cấu hình console. Giữ config\ và output\run-*."
    if (-not (Yes "Chắc chắn?")) { return }
    if (Dc down -v) { Remove-Item -Recurse -Force (Join-Path (Deploy-Dir) "output\console") -ErrorAction SilentlyContinue; Ok "Đã xóa — chọn mục 1 để cài lại" }
}
function A-Logs {
    if (-not (Need-Repo)) { return }
    Dc ps -a | Out-Null
    $svc = Ask "Service (mythcrawl/scopeweaver/bootstrap/burp-bridge)" "mythcrawl"
    Dc logs --tail 40 $svc | Out-Null
}

function Show-Menu {
    $r = if ($script:Repo) { $script:Repo } else { "chưa có" }
    Write-Host ""
    Write-Host "MythCrawl — cài đặt & vận hành   (repo: $r)" -ForegroundColor Cyan
    Write-Host "  1. Cài đặt đầy đủ (Docker → tải code → .env + config → build → chạy → kiểm tra)"
    Write-Host "  2. Kiểm tra & chẩn đoán (Burp, doctor, ScopeWeaver, thử đăng nhập) — kèm hướng dẫn sửa"
    Write-Host "  3. Cập nhật (code mới → build → chạy lại)"
    Write-Host "  4. Khởi động lại stack"
    Write-Host "  5. Bắt đầu crawl (tạo hội thoại với agent trong ScopeWeaver)"
    Write-Host "  6. Mở giao diện (MythCrawl /ui + ScopeWeaver)"
    Write-Host "  7. Xem log một service"
    Write-Host "  8. Việc phải làm tay (Burp, GLM, tài khoản)"
    Write-Host "  9. Dừng stack           10. Xóa sạch dữ liệu"
    Write-Host "  0. Thoát"
}
function Run-Choice($c) {
    switch ($c) {
        "1"  { A-Install }
        "2"  { if (Need-Repo) { Run-Checks } }
        "3"  { if ((Need-Repo) -and (Need-Docker) -and (Get-Code)) { Build-Up | Out-Null } }
        "4"  { if (Need-Repo) { if ((Dc down) -and (Dc up -d)) { Wait-Bootstrap | Out-Null } } }
        "5"  { A-Crawl }
        "6"  { if (Need-Repo) { Open-Urls } }
        "7"  { A-Logs }
        "8"  { Manual-Steps }
        "9"  { if ((Need-Repo) -and (Dc down)) { Ok "Đã dừng (dữ liệu giữ nguyên)" } }
        "10" { A-Reset }
        "0"  { exit 0 }
        default { Warn "Không có mục $c" }
    }
}

Find-Repo | Out-Null
if ($Choice) { Run-Choice $Choice; exit }
while ($true) {
    Show-Menu
    Run-Choice (Ask "Chọn" "1")
    if (-not $Choice) { Write-Host ""; Read-Host "Enter để về menu" | Out-Null }
}
