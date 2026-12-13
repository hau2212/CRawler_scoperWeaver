<#
.SYNOPSIS
  ARTEX V7 Windows Toolkit: install, run, operate (proxy/register) and remove ARTEX
  with the api-recon UI crawler skill on any Windows 10/11 machine.

.DESCRIPTION
  Run ArtexToolkit.cmd (double-click) or:
    powershell -NoProfile -ExecutionPolicy Bypass -File ArtexToolkit.ps1
  Non-interactive:  -Action install|doctor|start|stop|status|update|uninstall

  Every step prints what it does and why, and is written with a timestamp to
  <workspace>\logs\audit-<date>.log, so a stuck step is easy to locate.
  Compatible with Windows PowerShell 5.1 (fresh Windows) and PowerShell 7.
#>
[CmdletBinding()]
param(
    [string]$Action = '',
    [switch]$Resume,
    [string]$Workspace = '',
    # Set by the UAC relaunch: keep the new Admin window open after an -Action.
    [switch]$Elevated
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
$env:WSL_UTF8 = '1'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }

# ------------------------------------------------------------------ console font
# Windows PowerShell 5.1 windows often use "Lucida Console", which has no glyphs for
# Vietnamese letters such as ặ ể ườ ộ: the menu showed blanks in their place. Switch
# this console window (only) to Consolas, which has them. Windows Terminal draws its
# own font, and a redirected output has no window: both are left alone.
function Set-VietnameseConsoleFont {
    if ($env:WT_SESSION) { return }
    try { if ([Console]::IsOutputRedirected) { return } } catch { return }
    try {
        if (-not ('ArtexConsoleFont' -as [type])) {
            Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ArtexConsoleFont {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct FontInfoEx {
        public uint cbSize; public uint nFont; public short X; public short Y;
        public int FontFamily; public int FontWeight;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string FaceName;
    }
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr GetStdHandle(int handle);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool GetCurrentConsoleFontEx(IntPtr h, bool max, ref FontInfoEx info);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool SetCurrentConsoleFontEx(IntPtr h, bool max, ref FontInfoEx info);
    public static string Ensure(string face, string goodFaces) {
        IntPtr h = GetStdHandle(-11);
        FontInfoEx f = new FontInfoEx();
        f.cbSize = (uint)Marshal.SizeOf(f);
        if (!GetCurrentConsoleFontEx(h, false, ref f)) return "no-console";
        foreach (string g in goodFaces.Split('|')) { if (f.FaceName == g) return "kept " + f.FaceName; }
        string old = f.FaceName;
        f.nFont = 0; f.X = 0; f.Y = (short)(f.Y < 16 ? 16 : f.Y);
        f.FontFamily = 54; f.FontWeight = 400; f.FaceName = face;
        return SetCurrentConsoleFontEx(h, false, ref f) ? "set " + face + " (was " + old + ")" : "set-failed";
    }
}
'@
        }
        $Script:FontResult = [ArtexConsoleFont]::Ensure('Consolas', 'Consolas|Cascadia Mono|Cascadia Code|Courier New')
    } catch { $Script:FontResult = 'error: ' + $_.Exception.Message }
    # A wider window keeps the two-column menu on one screen.
    try {
        $ui = $Host.UI.RawUI
        if ($ui.WindowSize.Width -lt 100 -and $ui.MaxPhysicalWindowSize.Width -ge 100) {
            if ($ui.BufferSize.Width -lt 100) { $ui.BufferSize = New-Object Management.Automation.Host.Size(100, [Math]::Max($ui.BufferSize.Height, 3000)) }
            $ui.WindowSize = New-Object Management.Automation.Host.Size(100, [Math]::Min([Math]::Max($ui.WindowSize.Height, 40), $ui.MaxPhysicalWindowSize.Height))
        }
    } catch { }
}
$Script:FontResult = ''
Set-VietnameseConsoleFont

# ------------------------------------------------------------------ constants
$Script:ToolkitVersion = '1.1.1'
$Script:RepoUrl        = 'https://github.com/hau2212/CRawler_scoperWeaver.git'
$Script:RepoZip        = 'https://codeload.github.com/hau2212/CRawler_scoperWeaver/zip/refs/heads/{0}'
$Script:DefaultBranch  = 'artex-final-demo'
$Script:DefaultWs      = 'C:\ARTEX-Workspace'
$Script:ConfigDir      = Join-Path $env:ProgramData 'ArtexToolkit'
$Script:ConfigFile     = Join-Path $Script:ConfigDir 'toolkit.json'
$Script:DockerExe      = 'C:\Program Files\Docker\Docker\resources\bin\docker.exe'
$Script:DockerDesktop  = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
$Script:DockerInstallerUrl = 'https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe'
$Script:WebUrl         = 'http://localhost:8787'
$Script:OpPy           = '/opt/crawler-poc/.venv/bin/python'
$Script:OpCtl          = '/opt/operator/opctl.py'
$Script:IdentRe        = '^[A-Za-z0-9_-]{1,128}$'
# Account in menu 7: a tag or the real login username/email (no spaces, quotes, ':' or shell characters).
$Script:AccountRe      = '^[A-Za-z0-9_.@+-]{1,256}$'
$Script:LogFile        = $null
$Script:Cfg            = $null
$Script:LastCode       = 0

# ------------------------------------------------------------------ elevation
function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Admin)) {
    Write-Host 'Toolkit cần quyền Administrator (cài phần mềm, WSL, Docker). Đang mở lại với quyền Admin...' -ForegroundColor Yellow
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Elevated')
    if ($Action)    { $argList += @('-Action', $Action) }
    if ($Resume)    { $argList += '-Resume' }
    if ($Workspace) { $argList += @('-Workspace', "`"$Workspace`"") }
    try {
        Start-Process -FilePath 'powershell.exe' -ArgumentList $argList -Verb RunAs | Out-Null
    } catch {
        Write-Host 'Bạn đã từ chối UAC. Hãy chạy lại và chọn Yes.' -ForegroundColor Red
        Start-Sleep -Seconds 5
    }
    exit
}

# ------------------------------------------------------------------ logging
function Initialize-Log {
    param([string]$Dir)
    if (-not (Test-Path $Dir)) { New-Item -ItemType Directory -Path $Dir -Force | Out-Null }
    $Script:LogFile = Join-Path $Dir ('audit-{0}.log' -f (Get-Date -Format 'yyyyMMdd'))
}

function Write-Log {
    param([string]$Level, [string]$Message)
    if (-not $Script:LogFile) { Initialize-Log (Join-Path $Script:ConfigDir 'logs') }
    $line = '{0} [{1,-5}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    try { Add-Content -Path $Script:LogFile -Value $line -Encoding UTF8 } catch { }
}

function Say {
    param([string]$Message, [string]$Level = 'INFO', [string]$Color = '')
    $colors = @{ INFO = 'Gray'; OK = 'Green'; WARN = 'Yellow'; FAIL = 'Red'; STEP = 'Cyan'; SKIP = 'DarkGray'; WHY = 'DarkCyan' }
    if (-not $Color) { $Color = $colors[$Level]; if (-not $Color) { $Color = 'Gray' } }
    Write-Host $Message -ForegroundColor $Color
    Write-Log $Level $Message
}

function Hide-Secret {
    param([string]$Text)
    if ($null -eq $Text) { return $Text }
    $t = $Text -replace '(?i)(setup token\W*)\S+', '$1********'
    $t = $t -replace '(?i)(password|api[_-]?key|token)(\s*[=:]\s*)\S+', '$1$2********'
    return $t
}

# Run a native command, stream its output (indented) to console + audit log, return exit code.
function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments, [switch]$Quiet, [string]$WorkDir = '')
    $shown = ($Arguments | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join ' '
    Write-Log 'CMD' ("{0} {1}" -f $Exe, (Hide-Secret $shown))
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $code = $null
    if ($WorkDir) { Push-Location $WorkDir }
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object {
            # PS 5.1 wraps stderr lines in ErrorRecords; an empty one prints as the type name.
            $raw = if ($_ -is [Management.Automation.ErrorRecord]) { [string]$_.Exception.Message } else { [string]$_ }
            if ($raw -eq 'System.Management.Automation.RemoteException') { $raw = '' }
            $s = Hide-Secret $raw
            if (-not $Quiet) { Write-Host ('    | ' + $s) -ForegroundColor DarkGray }
            Write-Log 'OUT' $s
        }
        $code = $LASTEXITCODE
    } finally {
        if ($WorkDir) { Pop-Location }
        $ErrorActionPreference = $old
    }
    if ($null -eq $code) { $code = 0 }
    Write-Log 'CMD' "exit=$code"
    return $code
}

# Run a native command and return its stdout lines (no console echo).
function Get-NativeOutput {
    param([string]$Exe, [string[]]$Arguments, [string]$WorkDir = '')
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    if ($WorkDir) { Push-Location $WorkDir }
    try {
        $out = & $Exe @Arguments 2>$null
        $Script:LastCode = $LASTEXITCODE
    } catch {
        $out = @(); $Script:LastCode = 1
    } finally {
        if ($WorkDir) { Pop-Location }
        $ErrorActionPreference = $old
    }
    return $out
}

# ------------------------------------------------------------------ steps
$Script:StepFailed = $false
function Invoke-Step {
    param([int]$No, [int]$Total, [string]$Title, [string]$Why, [scriptblock]$Do)
    if ($Script:StepFailed) { return $false }
    Write-Host ''
    Say ('[BƯỚC {0:D2}/{1:D2}] {2}' -f $No, $Total, $Title) 'STEP'
    Say ('    Mục đích: ' + $Why) 'WHY'
    $sw = [Diagnostics.Stopwatch]::StartNew()
    try {
        $result = & $Do
        $sec = [int]$sw.Elapsed.TotalSeconds
        $text = [string]($result | Select-Object -Last 1)
        if ($text -like 'SKIP*') {
            Say ('    => BỎ QUA ({0}s): {1}' -f $sec, $text.Substring(4).Trim(': ')) 'SKIP'
        } else {
            if (-not $text) { $text = 'xong' }
            Say ('    => OK ({0}s): {1}' -f $sec, $text) 'OK'
        }
        return $true
    } catch {
        $Script:StepFailed = $true
        $sec = [int]$sw.Elapsed.TotalSeconds
        Say ('    => LỖI sau {0}s: {1}' -f $sec, $_.Exception.Message) 'FAIL'
        Say ('    Đang bị dừng tại BƯỚC {0:D2} "{1}". Log chi tiết: {2}' -f $No, $Title, $Script:LogFile) 'FAIL'
        Say '    Sửa nguyên nhân rồi chạy lại mục 1: các bước đã xong sẽ tự được bỏ qua.' 'WARN'
        return $false
    }
}

function Confirm-Choice {
    param([string]$Question, [bool]$Default = $true)
    $suffix = if ($Default) { '[Y/n]' } else { '[y/N]' }
    $a = Read-Host "$Question $suffix"
    Write-Log 'ASK' "$Question -> '$a'"
    if ([string]::IsNullOrWhiteSpace($a)) { return $Default }
    return ($a.Trim().ToLower() -in @('y', 'yes', 'c', 'co', 'có'))
}

function Read-Value {
    param([string]$Prompt, [string]$Default = '', [string]$Pattern = '', [string]$Hint = '')
    while ($true) {
        $p = if ($Default) { "$Prompt [$Default]" } else { $Prompt }
        $v = Read-Host $p
        if ([string]::IsNullOrWhiteSpace($v)) { $v = $Default }
        $v = $v.Trim()
        if (-not $Pattern -or $v -match $Pattern) { Write-Log 'ASK' "$Prompt -> '$v'"; return $v }
        Write-Host "  Giá trị không hợp lệ. $Hint" -ForegroundColor Yellow
    }
}

function Pause-Menu { Write-Host ''; [void](Read-Host 'Nhấn Enter để quay lại menu') }

# ------------------------------------------------------------------ config
function New-Config {
    return [pscustomobject]@{
        Version        = $Script:ToolkitVersion
        WorkspaceRoot  = ''
        Branch         = $Script:DefaultBranch
        ComposeProject = 'artex'
        Phase          = ''
        InstalledByToolkit = [pscustomobject]@{ Git = $false; DockerDesktop = $false; Wsl = $false; DefenderExclusion = $false }
        UpdatedAt      = ''
    }
}

function Get-Config {
    if ($Script:Cfg) { return $Script:Cfg }
    $cfg = New-Config
    if (Test-Path $Script:ConfigFile) {
        try {
            $raw = Get-Content -Raw -Path $Script:ConfigFile | ConvertFrom-Json
            foreach ($p in $raw.PSObject.Properties) {
                if ($p.Name -eq 'InstalledByToolkit') {
                    foreach ($q in $p.Value.PSObject.Properties) {
                        if ($cfg.InstalledByToolkit.PSObject.Properties.Name -contains $q.Name) { $cfg.InstalledByToolkit.($q.Name) = [bool]$q.Value }
                    }
                } elseif ($cfg.PSObject.Properties.Name -contains $p.Name) { $cfg.($p.Name) = $p.Value }
            }
        } catch { Write-Log 'WARN' "config unreadable: $($_.Exception.Message)" }
    }
    $Script:Cfg = $cfg
    return $cfg
}

function Save-Config {
    $cfg = Get-Config
    $cfg.UpdatedAt = (Get-Date -Format 's')
    if (-not (Test-Path $Script:ConfigDir)) { New-Item -ItemType Directory -Path $Script:ConfigDir -Force | Out-Null }
    $json = $cfg | ConvertTo-Json -Depth 4
    [IO.File]::WriteAllText($Script:ConfigFile, $json, (New-Object Text.UTF8Encoding($false)))
    if ($cfg.WorkspaceRoot -and (Test-Path $cfg.WorkspaceRoot)) {
        [IO.File]::WriteAllText((Join-Path $cfg.WorkspaceRoot 'toolkit.json'), $json, (New-Object Text.UTF8Encoding($false)))
    }
}

function Get-Ws { return (Get-Config).WorkspaceRoot }
function Get-RepoDir { return (Join-Path (Get-Ws) 'repo') }

# The repo is cloned with --single-branch, so remote.origin.fetch only maps the branch it
# was cloned from. "git fetch origin <other>" then leaves origin/<other> missing or stale and
# "merge --ff-only origin/<other>" fails or silently does nothing. Fetch with an explicit
# refspec and keep the branch in the remote's fetch list.
function Update-RepoBranch {
    param([string]$Git, [string]$Repo, [string]$Branch)
    $spec = "+refs/heads/${Branch}:refs/remotes/origin/${Branch}"
    if ((Invoke-Native $Git @('-C', $Repo, 'fetch', 'origin', $spec)) -ne 0) { throw "git fetch nhánh $Branch thất bại (mạng, hoặc nhánh không tồn tại trên origin)." }
    # Only after a successful fetch, so a mistyped Branch leaves no broken refspec behind.
    $specs = @(Get-NativeOutput $Git @('-C', $Repo, 'config', '--get-all', 'remote.origin.fetch'))
    if (($specs -notcontains $spec) -and ($specs -notcontains '+refs/heads/*:refs/remotes/origin/*')) {
        [void](Invoke-Native $Git @('-C', $Repo, 'remote', 'set-branches', '--add', 'origin', $Branch))
    }
}

# Check out the configured branch, creating a local tracking branch the first time.
function Switch-RepoBranch {
    param([string]$Git, [string]$Repo, [string]$Branch)
    $cur = [string](Get-NativeOutput $Git @('-C', $Repo, 'rev-parse', '--abbrev-ref', 'HEAD'))
    if ($cur.Trim() -eq $Branch) { return }
    [void](Get-NativeOutput $Git @('-C', $Repo, 'show-ref', '--verify', '--quiet', "refs/heads/$Branch"))
    $a = if ($Script:LastCode -eq 0) { @('-C', $Repo, 'checkout', $Branch) } else { @('-C', $Repo, 'checkout', '-b', $Branch, '--track', "origin/$Branch") }
    if ((Invoke-Native $Git $a) -ne 0) { throw "Không chuyển được repo sang nhánh $Branch." }
}

# ------------------------------------------------------------------ environment detection
function Update-PathEnv {
    $m = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$m;$u"
    if ((Test-Path $Script:DockerExe) -and ($env:Path -notlike '*Docker\Docker\resources\bin*')) {
        $env:Path += ';' + (Split-Path $Script:DockerExe)
    }
}

function Get-GitExe {
    $c = Get-Command git.exe -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    foreach ($p in @('C:\Program Files\Git\cmd\git.exe', 'C:\Program Files (x86)\Git\cmd\git.exe')) { if (Test-Path $p) { return $p } }
    return $null
}

function Get-DockerExe {
    $c = Get-Command docker.exe -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    if (Test-Path $Script:DockerExe) { return $Script:DockerExe }
    return $null
}

function Test-Winget { return [bool](Get-Command winget.exe -ErrorAction SilentlyContinue) }

function Test-DockerEngine {
    $d = Get-DockerExe
    if (-not $d) { return $false }
    $v = Get-NativeOutput $d @('info', '--format', '{{.ServerVersion}}')
    return ($Script:LastCode -eq 0 -and $v)
}

function Get-ComposeVersion {
    $d = Get-DockerExe
    if (-not $d) { return $null }
    $v = Get-NativeOutput $d @('compose', 'version', '--short')
    if ($Script:LastCode -ne 0 -or -not $v) { return $null }
    $s = ([string]($v | Select-Object -First 1)).Trim().TrimStart('v')
    try { return [version]($s -replace '[^0-9.].*$', '') } catch { return $null }
}

function Test-WslReady {
    $wsl = Join-Path $env:SystemRoot 'System32\wsl.exe'
    if (-not (Test-Path $wsl)) { return $false }
    [void](Get-NativeOutput $wsl @('--status'))
    return ($Script:LastCode -eq 0)
}

function Test-PortListening {
    param([int]$Port)
    try { if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) { return $true } } catch { }
    # Docker Desktop (notably with WSL networkingMode=mirrored) serves published ports
    # without a listener visible to Get-NetTCPConnection/netstat: try to connect too.
    $c = New-Object Net.Sockets.TcpClient
    try {
        $ar = $c.BeginConnect('127.0.0.1', $Port, $null, $null)
        if (-not $ar.AsyncWaitHandle.WaitOne(700)) { return $false }
        $c.EndConnect($ar)
        return $true
    } catch { return $false } finally { $c.Close() }
}

function Test-Url {
    param([string]$Url, [int]$Timeout = 10)
    # "localhost" resolves to ::1 first; Docker publishes on 127.0.0.1 only and, with WSL
    # mirrored networking, [::1] hangs instead of refusing. PS 5.1 never falls back to IPv4.
    $Url = $Url -replace '^(https?://)localhost([:/]|$)', '${1}127.0.0.1$2'
    try {
        $r = Invoke-WebRequest -Uri $Url -Method Head -UseBasicParsing -TimeoutSec $Timeout
        return $true
    } catch [System.Net.WebException] {
        return ($null -ne $_.Exception.Response)   # any HTTP answer = reachable
    } catch {
        if ($_.Exception.PSObject.Properties.Name -contains 'Response' -and $_.Exception.Response) { return $true }
        return $false
    }
}

# ------------------------------------------------------------------ compose helpers
function Get-ComposeArgs {
    param([switch]$Lab)
    $repo = Get-RepoDir
    $a = @('compose', '-p', (Get-Config).ComposeProject, '--project-directory', $repo,
           '-f', (Join-Path $repo 'docker-compose.yml'), '-f', (Join-Path $repo 'windows\compose.windows.yml'))
    if ($Lab) { $a += @('--profile', 'lab') }
    return $a
}

function Invoke-Compose {
    param([string[]]$Arguments, [switch]$Lab, [switch]$Quiet)
    $d = Get-DockerExe
    if (-not $d) { throw 'Chưa có Docker. Chạy mục 1 (cài đặt) trước.' }
    return (Invoke-Native $d ((Get-ComposeArgs -Lab:$Lab) + $Arguments) -Quiet:$Quiet -WorkDir (Get-RepoDir))
}

function Get-ComposeOutput {
    param([string[]]$Arguments)
    $d = Get-DockerExe
    if (-not $d) { return @() }
    return (Get-NativeOutput $d ((Get-ComposeArgs) + $Arguments) -WorkDir (Get-RepoDir))
}

function Get-RunningServices {
    if (-not (Test-Path (Join-Path (Get-RepoDir) 'windows\compose.windows.yml'))) { return @() }
    $s = Get-ComposeOutput @('ps', '--status', 'running', '--services')
    if ($Script:LastCode -ne 0) { return @() }
    return @($s | Where-Object { $_ })
}

function Invoke-Operator {
    param([string[]]$OpArgs, [switch]$Capture)
    $base = @('exec', '-T', 'operator', $Script:OpPy, $Script:OpCtl) + $OpArgs
    if ($Capture) { return (Get-ComposeOutput $base) }
    return (Invoke-Compose $base)
}

# Lab write policy (project write_policy=lab_full) needs ARTEX_CRAWL_LAB_WRITES=1
# for both ARTEX and the operator; compose reads it from repo\.env.
function Enable-LabWrites {
    $envFile = Join-Path (Get-RepoDir) '.env'
    if (-not (Test-Path -LiteralPath $envFile)) { Say 'Không thấy repo\.env: chạy mục 1 trước.' 'FAIL'; return $false }
    $lines = @(Get-Content -LiteralPath $envFile -Encoding UTF8)
    if ($lines -match '^ARTEX_CRAWL_LAB_WRITES=1\s*$') { return $true }
    Say '  Bật lab_full cần đặt ARTEX_CRAWL_LAB_WRITES=1 và khởi động lại ARTEX + operator.' 'WARN'
    Say '  Các proxy đang chạy (mục 7) sẽ dừng; tạo lại batch + register sau khi lưu project.' 'WARN'
    if (-not (Confirm-Choice 'Tiếp tục?' $false)) { return $false }
    $lines = @($lines | Where-Object { $_ -notmatch '^ARTEX_CRAWL_LAB_WRITES=' }) + 'ARTEX_CRAWL_LAB_WRITES=1'
    # UTF-8 without BOM: a BOM would corrupt the first variable name for compose.
    [IO.File]::WriteAllText($envFile, (($lines -join "`n") + "`n"), (New-Object Text.UTF8Encoding($false)))
    Write-Log 'INFO' 'ARTEX_CRAWL_LAB_WRITES=1 written to repo .env'
    if ((Invoke-Compose @('up', '-d')) -ne 0) { Say 'docker compose up thất bại.' 'FAIL'; return $false }
    for ($i = 0; $i -lt 30; $i++) {
        if ((Get-RunningServices) -contains 'operator') { Start-Sleep -Seconds 3; return $true }
        Start-Sleep -Seconds 2
    }
    Say 'Operator chưa chạy lại sau 60 giây.' 'FAIL'
    return $false
}

function Assert-StackRunning {
    $svc = Get-RunningServices
    foreach ($s in @('artex', 'operator')) {
        if ($svc -notcontains $s) { throw "Service '$s' chưa chạy. Dùng mục 3 (Khởi động ARTEX) trước." }
    }
}

# ------------------------------------------------------------------ install pieces
function Install-WithWinget {
    param([string]$Id, [string]$Name)
    if (-not (Test-Winget)) { return $false }
    Say "    Cài $Name bằng winget (id=$Id)..."
    $code = Invoke-Native 'winget.exe' @('install', '--id', $Id, '-e', '--silent', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
    Update-PathEnv
    # 0 = installed, -1978335189 = already installed / no upgrade
    return ($code -eq 0 -or $code -eq -1978335189 -or $code -eq -1978335135)
}

function Save-Download {
    param([string]$Url, [string]$Name)
    $dir = Join-Path $env:TEMP 'ArtexToolkit'
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    $out = Join-Path $dir $Name
    Say "    Tải $Url"
    $wc = New-Object Net.WebClient
    $wc.DownloadFile($Url, $out)
    Say ('    Đã tải {0:N0} MB -> {1}' -f ((Get-Item $out).Length / 1MB), $out)
    return $out
}

function Wait-DockerEngine {
    param([int]$TimeoutSec = 420)
    if (Test-DockerEngine) { return $true }
    if (Test-Path $Script:DockerDesktop) {
        Say '    Khởi động Docker Desktop (lần đầu có thể mất 1-5 phút)...'
        # Through explorer.exe so Docker Desktop runs as the signed-in user, not elevated.
        Start-Process -FilePath 'explorer.exe' -ArgumentList "`"$($Script:DockerDesktop)`"" | Out-Null
    }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $next = 0
    while ($sw.Elapsed.TotalSeconds -lt $TimeoutSec) {
        Start-Sleep -Seconds 5
        if (Test-DockerEngine) { return $true }
        if ($sw.Elapsed.TotalSeconds -ge $next) {
            Say ('    ... đang chờ Docker Engine ({0}s/{1}s). Nếu Docker Desktop hiện hộp thoại (điều khoản, đăng nhập) hãy bấm Accept/Skip.' -f [int]$sw.Elapsed.TotalSeconds, $TimeoutSec) 'WARN'
            $next += 30
        }
    }
    return $false
}

function New-RandomHex {
    param([int]$Bytes = 24)
    $b = New-Object byte[] $Bytes
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    return (($b | ForEach-Object { $_.ToString('x2') }) -join '')
}

function Register-Resume {
    $ws = Get-Ws
    $script = Join-Path $ws 'toolkit\ArtexToolkit.ps1'
    if (-not (Test-Path $script)) { $script = $PSCommandPath }
    $cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$script`" -Action install -Resume"
    New-Item -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce' -Force | Out-Null
    Set-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce' -Name 'ArtexToolkitResume' -Value $cmd
    Write-Log 'INFO' "RunOnce registered: $cmd"
}

function Unregister-Resume {
    Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce' -Name 'ArtexToolkitResume' -ErrorAction SilentlyContinue
}

function Copy-ToolkitToWorkspace {
    $ws = Get-Ws
    $dst = Join-Path $ws 'toolkit'
    if (-not (Test-Path $dst)) { New-Item -ItemType Directory -Path $dst -Force | Out-Null }
    $src = Split-Path -Parent $PSCommandPath
    if ((Resolve-Path $src).Path.TrimEnd('\') -ieq (Resolve-Path $dst).Path.TrimEnd('\')) { return }
    foreach ($f in @('ArtexToolkit.ps1', 'ArtexToolkit.cmd', 'README.vi.md')) {
        $p = Join-Path $src $f
        if (Test-Path $p) { Copy-Item $p (Join-Path $dst $f) -Force }
    }
}

function Select-Workspace {
    param([switch]$Force)
    $cfg = Get-Config
    $def = if ($Workspace) { $Workspace } elseif ($cfg.WorkspaceRoot) { $cfg.WorkspaceRoot } else { $Script:DefaultWs }
    # A known workspace (saved, or given with -Workspace) is still prepared and saved
    # below: returning early here left toolkit.json unwritten, so the next run forgot it.
    if ($cfg.WorkspaceRoot -and -not $Force) { $ws = $cfg.WorkspaceRoot }
    elseif ($Resume -or $Action) { $ws = $def } else {
        Write-Host ''
        Write-Host 'Workspace = thư mục chung chứa mọi thứ của toolkit + ARTEX:' -ForegroundColor Cyan
        Write-Host ('   repo\       mã nguồn ARTEX (nhánh {0})' -f $cfg.Branch)
        Write-Host '   manifests\  file sessions.json đã register (để upload khi tạo task)'
        Write-Host '   backups\    bản sao lưu dữ liệu'
        Write-Host '   logs\       nhật ký audit của toolkit'
        Write-Host '   toolkit\    bản sao script này'
        $ws = Read-Value 'Đường dẫn workspace' $def '^[A-Za-z]:\\' 'Nhập đường dẫn tuyệt đối, ví dụ D:\ARTEX-Workspace'
    }
    $ws = $ws.TrimEnd('\')
    if ($ws -match '^[A-Za-z]:$') { throw 'Không dùng gốc ổ đĩa làm workspace, hãy chọn một thư mục con.' }
    foreach ($sub in @('', 'repo', 'manifests', 'backups', 'logs', 'toolkit')) {
        $p = if ($sub) { Join-Path $ws $sub } else { $ws }
        if (-not (Test-Path $p)) { New-Item -ItemType Directory -Path $p -Force | Out-Null }
    }
    $cfg.WorkspaceRoot = $ws
    Initialize-Log (Join-Path $ws 'logs')
    Save-Config
    Copy-ToolkitToWorkspace
    return $ws
}

# ------------------------------------------------------------------ 1. full install
function Invoke-FullInstall {
    $Script:StepFailed = $false
    $cfg = Get-Config
    $T = 13
    Say ('==== CÀI ĐẶT TỰ ĐỘNG ARTEX V7 (toolkit {0}) {1} ====' -f $Script:ToolkitVersion, $(if ($Resume) { '- TIẾP TỤC SAU KHỞI ĐỘNG LẠI' } else { '' })) 'STEP'
    Say 'Mỗi bước in ra mục đích và kết quả; chạy lại an toàn, bước đã xong sẽ được bỏ qua.'
    $wantLab = $true
    $wantDefender = $false

    [void](Invoke-Step 1 $T 'Kiểm tra máy (quyền Admin, Windows, CPU ảo hoá, RAM, ổ đĩa, Internet)' 'Phát hiện sớm điều kiện không đạt thay vì lỗi giữa chừng.' {
        if (-not (Test-Admin)) { throw 'Cần quyền Administrator.' }
        $os = Get-CimInstance Win32_OperatingSystem
        $build = [int]$os.BuildNumber
        Say ("    Windows: {0} (build {1}, {2})" -f $os.Caption, $build, $os.OSArchitecture)
        if ($build -lt 19041) { throw "Windows build $build quá cũ: cần Windows 10 2004 (19041) trở lên cho WSL2." }
        if (-not [Environment]::Is64BitOperatingSystem) { throw 'Cần Windows 64-bit.' }
        $cs = Get-CimInstance Win32_ComputerSystem
        $ramGb = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
        Say "    RAM: $ramGb GB"
        if ($ramGb -lt 8) { Say '    Cảnh báo: dưới 8 GB RAM, build/chạy ARTEX có thể chậm.' 'WARN' }
        $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
        $virt = $cs.HypervisorPresent -or $cpu.VirtualizationFirmwareEnabled
        Say ("    Ảo hoá CPU: {0}" -f $(if ($virt) { 'bật' } else { 'TẮT' }))
        if (-not $virt) { throw 'Ảo hoá (Intel VT-x / AMD-V) đang tắt trong BIOS/UEFI. Bật nó rồi chạy lại (Docker/WSL2 cần).' }
        $freeGb = [math]::Round((Get-PSDrive ($env:SystemDrive.TrimEnd(':'))).Free / 1GB, 1)
        Say "    Dung lượng trống ổ ${env:SystemDrive}: $freeGb GB"
        if ($freeGb -lt 25) { throw "Cần >= 25 GB trống trên ổ hệ thống (Docker image + WSL), hiện còn $freeGb GB." }
        foreach ($u in @('https://github.com', 'https://registry-1.docker.io/v2/')) {
            if (-not (Test-Url $u)) { throw "Không truy cập được $u (kiểm tra Internet/proxy/firewall)." }
            Say "    Internet OK: $u"
        }
        'máy đạt yêu cầu'
    })

    [void](Invoke-Step 2 $T 'Chọn/tạo workspace chung' 'Gom repo, manifests, backups, logs vào một chỗ để dễ quản lý và dễ xoá.' {
        $ws = Select-Workspace
        "workspace = $ws"
    })

    if (-not $Script:StepFailed -and -not $Resume -and -not $Action) {
        Write-Host ''
        $wantLab = Confirm-Choice 'Cài kèm lab mục tiêu OWASP Juice Shop (cổng 5000) để demo?' $true
        Write-Host '  Windows Defender đôi khi xoá file PoC trong skills/php2shell khi clone. Có thể thêm workspace vào danh sách loại trừ.' -ForegroundColor DarkGray
        $wantDefender = Confirm-Choice 'Thêm workspace vào Defender exclusion (chỉ thư mục này)?' $false
    }

    [void](Invoke-Step 3 $T 'Kiểm tra winget (trình cài gói của Windows)' 'winget cài Git/Docker tự động; nếu thiếu toolkit sẽ tải trực tiếp bộ cài.' {
        if (Test-Winget) { return 'SKIP: winget đã có' }
        try {
            Add-AppxPackage -RegisterByFamilyName -MainPackage Microsoft.DesktopAppInstaller_8wekyb3d8bbwe -ErrorAction Stop
            Update-PathEnv
        } catch { Write-Log 'WARN' "winget register failed: $($_.Exception.Message)" }
        if (Test-Winget) { 'đã kích hoạt winget' } else { 'SKIP: không có winget, sẽ dùng bộ cài tải trực tiếp' }
    })

    [void](Invoke-Step 4 $T 'Cài Git' "Cần git để tải mã nguồn nhánh $($cfg.Branch) và cập nhật sau này." {
        if (Get-GitExe) { return ('SKIP: đã có ' + (Get-GitExe)) }
        $ok = Install-WithWinget 'Git.Git' 'Git'
        if (-not (Get-GitExe)) {
            $rel = Invoke-RestMethod -Uri 'https://api.github.com/repos/git-for-windows/git/releases/latest' -UseBasicParsing
            $asset = $rel.assets | Where-Object { $_.name -match '^Git-.*-64-bit\.exe$' } | Select-Object -First 1
            if (-not $asset) { throw 'Không tìm thấy bộ cài Git 64-bit.' }
            $exe = Save-Download $asset.browser_download_url $asset.name
            $code = Invoke-Native $exe @('/VERYSILENT', '/NORESTART', '/SUPPRESSMSGBOXES', '/SP-')
            Update-PathEnv
        }
        if (-not (Get-GitExe)) { throw 'Cài Git thất bại.' }
        $cfg.InstalledByToolkit.Git = $true; Save-Config
        'đã cài ' + (Get-GitExe)
    })

    [void](Invoke-Step 5 $T 'Bật WSL2 (Windows Subsystem for Linux)' 'Docker Desktop chạy các container Linux trên nền WSL2.' {
        if (Test-WslReady) {
            [void](Invoke-Native (Join-Path $env:SystemRoot 'System32\wsl.exe') @('--update') -Quiet)
            return 'SKIP: WSL2 đã sẵn sàng'
        }
        $wsl = Join-Path $env:SystemRoot 'System32\wsl.exe'
        $code = 1
        if (Test-Path $wsl) { $code = Invoke-Native $wsl @('--install', '--no-distribution') }
        if ($code -ne 0) {
            Say '    wsl --install không khả dụng, bật tính năng Windows bằng DISM...' 'WARN'
            [void](Invoke-Native 'dism.exe' @('/online', '/enable-feature', '/featurename:Microsoft-Windows-Subsystem-Linux', '/all', '/norestart'))
            [void](Invoke-Native 'dism.exe' @('/online', '/enable-feature', '/featurename:VirtualMachinePlatform', '/all', '/norestart'))
        }
        $cfg.InstalledByToolkit.Wsl = $true
        if (-not (Test-WslReady)) {
            $cfg.Phase = 'after-wsl-reboot'; Save-Config
            Register-Resume
            Say '    WSL2 cần KHỞI ĐỘNG LẠI máy. Sau khi đăng nhập lại, toolkit sẽ tự chạy tiếp (UAC sẽ hỏi quyền Admin).' 'WARN'
            if (Confirm-Choice 'Khởi động lại máy ngay bây giờ?' $true) {
                Write-Log 'INFO' 'rebooting for WSL'
                Restart-Computer -Force
                exit
            }
            throw 'Chưa khởi động lại: hãy khởi động lại máy rồi chạy lại mục 1.'
        }
        Save-Config
        'WSL2 đã bật'
    })

    [void](Invoke-Step 6 $T 'Cài Docker Desktop' 'ARTEX, Postgres, operator (proxy manager) và Juice Shop chạy bằng Docker.' {
        if (Get-DockerExe) { return ('SKIP: đã có Docker: ' + (Get-DockerExe)) }
        $ok = Install-WithWinget 'Docker.DockerDesktop' 'Docker Desktop'
        if (-not (Test-Path $Script:DockerDesktop)) {
            $exe = Save-Download $Script:DockerInstallerUrl 'DockerDesktopInstaller.exe'
            $code = Invoke-Native $exe @('install', '--quiet', '--accept-license', '--backend=wsl-2')
            if ($code -ne 0 -and $code -ne 3010) { throw "Bộ cài Docker Desktop trả về mã $code." }
        }
        Update-PathEnv
        if (-not (Get-DockerExe)) { throw 'Cài Docker Desktop thất bại.' }
        try { Add-LocalGroupMember -Group 'docker-users' -Member $env:USERNAME -ErrorAction Stop; Say "    Đã thêm $env:USERNAME vào nhóm docker-users." }
        catch { Write-Log 'INFO' "docker-users: $($_.Exception.Message)" }
        $cfg.InstalledByToolkit.DockerDesktop = $true; Save-Config
        'đã cài Docker Desktop'
    })

    [void](Invoke-Step 7 $T 'Khởi động Docker Engine + kiểm tra Docker Compose' 'Chờ engine sẵn sàng; overlay Windows cần Docker Compose >= 2.24.' {
        Update-PathEnv
        if (-not (Wait-DockerEngine)) {
            if ($cfg.InstalledByToolkit.DockerDesktop -and $cfg.Phase -ne 'after-docker-reboot') {
                $cfg.Phase = 'after-docker-reboot'; Save-Config
                Register-Resume
                Say '    Docker Desktop vừa cài thường cần đăng xuất/khởi động lại để nhóm docker-users và WSL có hiệu lực.' 'WARN'
                if (Confirm-Choice 'Khởi động lại máy ngay (toolkit tự chạy tiếp sau khi đăng nhập)?' $true) {
                    Restart-Computer -Force
                    exit
                }
            }
            throw 'Docker Engine chưa chạy sau 7 phút. Mở Docker Desktop, xử lý hộp thoại/lỗi (WSL update, ảo hoá) rồi chạy lại mục 1.'
        }
        $cv = Get-ComposeVersion
        if (-not $cv) { throw 'Không chạy được "docker compose".' }
        if ($cv -lt [version]'2.24') { throw "Docker Compose $cv quá cũ (cần >= 2.24). Cập nhật Docker Desktop." }
        $sv = Get-NativeOutput (Get-DockerExe) @('info', '--format', '{{.ServerVersion}} {{.OSType}}')
        if ([string]$sv -notmatch 'linux') { throw 'Docker đang ở chế độ Windows containers: chuột phải icon Docker -> Switch to Linux containers.' }
        "Docker $sv, Compose $cv"
    })

    [void](Invoke-Step 8 $T "Tải mã nguồn (git clone/pull nhánh $($cfg.Branch))" 'Lấy đúng code ARTEX V7 + skill api-recon + overlay Windows của nhánh đã chọn.' {
        $repo = Get-RepoDir
        $git = Get-GitExe
        if ($wantDefender -and -not $cfg.InstalledByToolkit.DefenderExclusion) {
            try { Add-MpPreference -ExclusionPath (Get-Ws); $cfg.InstalledByToolkit.DefenderExclusion = $true; Save-Config; Say '    Đã thêm Defender exclusion cho workspace.' }
            catch { Say "    Không thêm được Defender exclusion: $($_.Exception.Message)" 'WARN' }
        }
        if (Test-Path (Join-Path $repo '.git')) {
            if (-not $git) { throw 'Thiếu git để cập nhật repo.' }
            [void](Invoke-Native $git @('-C', $repo, 'config', 'core.autocrlf', 'false'))
            $dirty = Get-NativeOutput $git @('-C', $repo, 'status', '--porcelain', '--untracked-files=no')
            if ($dirty) { Say '    Repo có thay đổi cục bộ: chỉ fetch, không ghi đè.' 'WARN' }
            Update-RepoBranch $git $repo $cfg.Branch
            if (-not $dirty) {
                Switch-RepoBranch $git $repo $cfg.Branch
                if ((Invoke-Native $git @('-C', $repo, 'merge', '--ff-only', "origin/$($cfg.Branch)")) -ne 0) { throw 'Không fast-forward được (repo lệch nhánh).' }
            }
        } elseif ($git) {
            if ((Get-ChildItem -Force $repo -ErrorAction SilentlyContinue | Measure-Object).Count -gt 0) {
                throw "Thư mục $repo không trống và không phải repo git. Xoá/đổi tên nó rồi chạy lại."
            }
            # core.autocrlf=false: keep LF in shell/python files copied into Linux images.
            if ((Invoke-Native $git @('clone', '-c', 'core.autocrlf=false', '--branch', $cfg.Branch, '--single-branch', $Script:RepoUrl, $repo)) -ne 0) {
                throw 'git clone thất bại (mạng hoặc antivirus chặn file). Xem log.'
            }
        } else {
            $zip = Save-Download ($Script:RepoZip -f $cfg.Branch) 'artex.zip'
            $tmp = Join-Path $env:TEMP 'ArtexToolkit\unzip'
            if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
            Expand-Archive -Path $zip -DestinationPath $tmp -Force
            $inner = Get-ChildItem $tmp | Select-Object -First 1
            Get-ChildItem -Force $inner.FullName | Move-Item -Destination $repo -Force
        }
        foreach ($need in @('docker-compose.yml', 'windows\compose.windows.yml', 'windows\operator\opctl.py', 'skills\api-recon\SKILL.md')) {
            if (-not (Test-Path (Join-Path $repo $need))) { throw "Repo thiếu $need (sai nhánh?)." }
        }
        $head = if ($git -and (Test-Path (Join-Path $repo '.git'))) { [string](Get-NativeOutput $git @('-C', $repo, 'log', '-1', '--format=%h %s')) } else { 'zip' }
        "repo tại $repo ($head)"
    })

    [void](Invoke-Step 9 $T 'Tạo file cấu hình .env' 'Mật khẩu Postgres ngẫu nhiên, chỉ mở web ở 127.0.0.1; khoá API LLM có thể nhập sau trong web.' {
        $envFile = Join-Path (Get-RepoDir) '.env'
        if (Test-Path $envFile) {
            if (Select-String -Path $envFile -Pattern '^POSTGRES_PASSWORD=\S' -Quiet) { return 'SKIP: giữ nguyên .env hiện có' }
            # Toolkit 1.0.0 wrote the whole .env on one comment line: rebuild it.
            Say '    .env hiện có không chứa POSTGRES_PASSWORD hợp lệ: tạo lại.' 'WARN'
            Remove-Item -Force $envFile
        }
        $vol = '{0}_pgdata' -f $cfg.ComposeProject
        [void](Get-NativeOutput (Get-DockerExe) @('volume', 'inspect', $vol))
        if ($Script:LastCode -eq 0) {
            Say "    Volume $vol (database cũ) đã tồn tại nhưng .env mới sẽ có mật khẩu khác." 'WARN'
            if (Confirm-Choice "Xoá dữ liệu cũ của project '$($cfg.ComposeProject)' (containers + volumes) để cài sạch?" $false) {
                [void](Invoke-Compose @('down', '-v', '--remove-orphans') -Lab)
            } else { throw 'Hãy khôi phục .env cũ vào repo\.env hoặc đồng ý xoá dữ liệu cũ.' }
        }
        # Parentheses matter: "," binds tighter than "+", which would join all lines into one.
        $lines = @(
            ('# Generated by ArtexToolkit ' + (Get-Date -Format 's')),
            ('POSTGRES_PASSWORD=' + (New-RandomHex 24)),
            'ARTEX_BIND_ADDR=127.0.0.1'
        )
        if (-not $Resume -and -not $Action) {
            Write-Host '  (Tuỳ chọn) Nhập ANTHROPIC_API_KEY để ARTEX dùng ngay; Enter để bỏ qua và cấu hình LLM trong web.' -ForegroundColor DarkGray
            $sec = Read-Host 'ANTHROPIC_API_KEY' -AsSecureString
            $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
            if ($plain) { $lines += 'ANTHROPIC_API_KEY=' + $plain.Trim(); Write-Log 'INFO' 'ANTHROPIC_API_KEY provided (not logged)' }
        }
        # UTF-8 without BOM: a BOM would corrupt the first variable name for compose.
        [IO.File]::WriteAllText($envFile, (($lines -join "`n") + "`n"), (New-Object Text.UTF8Encoding($false)))
        'đã tạo repo\.env (mật khẩu không in ra màn hình)'
    })

    [void](Invoke-Step 10 $T 'Build + khởi động ARTEX (Postgres, ARTEX, operator)' 'Build image từ mã nguồn (lần đầu 10-30 phút tuỳ mạng), rồi chạy nền.' {
        Say '    Đang build. Dòng log của Docker hiện bên dưới; có thể lâu ở bước npm/playwright/go build.'
        $code = Invoke-Compose @('up', '-d', '--build')
        if ($code -ne 0) { throw "docker compose up thất bại (mã $code). Xem các dòng log ngay phía trên / file log." }
        'các service đã được khởi động'
    })

    [void](Invoke-Step 11 $T 'Kiểm tra sức khoẻ hệ thống' 'Xác nhận web lên, operator chạy, skill api-recon trong container đúng bản của repo và có playwright-cli.' {
        $sw = [Diagnostics.Stopwatch]::StartNew()
        while (-not (Test-Url "$($Script:WebUrl)/" 5)) {
            if ($sw.Elapsed.TotalSeconds -gt 240) { throw 'Web ARTEX không phản hồi sau 4 phút. Xem mục Logs -> artex.' }
            Start-Sleep -Seconds 5
        }
        Say "    Web OK: $($Script:WebUrl)"
        Assert-StackRunning
        # Compare with the VERSION line of the checked-out repo instead of a fixed number:
        # a hard-coded '2\.6' rejected every later skill release (2.7, 2.10...).
        $ver = ([string](Get-ComposeOutput @('exec', '-T', 'artex', 'sh', '-c', "grep -m1 '^VERSION' /app/skills/api-recon/scripts/crawlstate.py"))).Trim()
        $repoSkill = Join-Path (Get-RepoDir) 'skills\api-recon\scripts\crawlstate.py'
        $want = if (Test-Path -LiteralPath $repoSkill) { [string](Select-String -LiteralPath $repoSkill -Pattern '^VERSION' | Select-Object -First 1 | ForEach-Object { $_.Line.Trim() }) } else { '' }
        if (-not $ver) { throw 'Không đọc được VERSION của skill api-recon trong container (/app/skills/api-recon/scripts/crawlstate.py).' }
        if ($want -and $ver -ne $want) { throw "Skill api-recon trong container ($ver) khác bản trong repo ($want). Chạy lại mục 1 hoặc 12 để build lại." }
        Say "    Skill api-recon: $ver"
        $pw = Get-ComposeOutput @('exec', '-T', 'artex', 'playwright-cli', '--version')
        Say "    playwright-cli: $pw"
        $pl = Invoke-Operator @('project-list') -Capture
        Say ('    Operator OK, projects: ' + (($pl | Where-Object { $_ }) -join '; '))
        'mọi thành phần đang chạy'
    })

    [void](Invoke-Step 12 $T 'Lab mục tiêu Juice Shop + project mẫu PRJ-001' 'Có sẵn mục tiêu hợp lệ để demo crawl ngay (http://host.docker.internal:5000).' {
        if (-not $wantLab) { return 'SKIP: không cài lab' }
        if (Test-PortListening 5000) {
            Say '    Cổng 5000 đã có dịch vụ đang chạy (có thể là Juice Shop sẵn có): dùng luôn.' 'WARN'
        } else {
            if ((Invoke-Compose @('up', '-d', 'juice-shop') -Lab) -ne 0) { throw 'Không chạy được Juice Shop.' }
            $sw = [Diagnostics.Stopwatch]::StartNew()
            while (-not (Test-Url 'http://127.0.0.1:5000/' 5)) {
                if ($sw.Elapsed.TotalSeconds -gt 180) { throw 'Juice Shop không phản hồi ở cổng 5000.' }
                Start-Sleep -Seconds 5
            }
        }
        $pl = Invoke-Operator @('project-list', '--json') -Capture
        if ([string]$pl -match '"PRJ-001"') { return 'SKIP: project PRJ-001 đã có' }
        if ((Invoke-Operator @('project-add', '--id', 'PRJ-001', '--target', 'http://host.docker.internal:5000', '--post-path', '/rest/user/login')) -ne 0) {
            throw 'Không tạo được project PRJ-001.'
        }
        'Juice Shop: http://localhost:5000 ; project PRJ-001 (GET/HEAD + POST /rest/user/login)'
    })

    [void](Invoke-Step 13 $T 'Hoàn tất: lấy setup token + mở trình duyệt' 'Lần đầu vào web cần setup token để tạo tài khoản admin ARTEX.' {
        $cfg.Phase = 'installed'; Save-Config
        Unregister-Resume
        Show-SetupToken
        Start-Process $Script:WebUrl
        'đã mở ' + $Script:WebUrl
    })

    Write-Host ''
    if ($Script:StepFailed) {
        Say 'CÀI ĐẶT CHƯA XONG. Xem dòng LỖI phía trên; sửa rồi chạy lại mục 1.' 'FAIL'
    } else {
        Say '==== CÀI ĐẶT XONG ====' 'OK'
        Say 'Tiếp theo: mục 6 (project) -> mục 7 (tạo proxy) -> mục 8 (register) -> mục 9 (hướng dẫn tạo task scan).' 'OK'
    }
}

function Show-SetupToken {
    # ARTEX prints "Setup token for the /setup page: <32 hex>" on stderr at each start until setup.
    $logs = Get-ComposeOutput @('logs', '--no-log-prefix', 'artex')
    $line = $logs | Where-Object { $_ -match 'Setup token for the /setup page:\s*[0-9a-f]{32}' } | Select-Object -Last 1
    if ($line -and ([string]$line -match '([0-9a-f]{32})\s*$')) {
        Write-Host ''
        Write-Host '  Lần đầu mở web sẽ hỏi SETUP TOKEN (chỉ dùng 1 lần):' -ForegroundColor Cyan
        Write-Host ('  SETUP TOKEN: ' + $Matches[1]) -ForegroundColor White
        Write-Log 'INFO' 'setup token shown on console (not logged)'
    } else {
        Say '    Không thấy setup token trong log (đã setup trước đó?). Đăng nhập bằng tài khoản admin đã tạo.' 'INFO'
    }
}

# ------------------------------------------------------------------ 2. doctor
function Invoke-Doctor {
    Say '==== KIỂM TRA MÔI TRƯỜNG ====' 'STEP'
    Update-PathEnv
    $cfg = Get-Config
    $rows = New-Object System.Collections.ArrayList
    function Add-Row($name, $ok, $detail, $fix) { [void]$rows.Add([pscustomobject]@{ Kiem_tra = $name; Trang_thai = $(if ($ok -eq $true) { 'OK' } elseif ($ok -eq $false) { 'THIẾU' } else { 'CẢNH BÁO' }); Chi_tiet = $detail; Cach_sua = $fix }) }

    $os = Get-CimInstance Win32_OperatingSystem
    Add-Row 'Windows' ([int]$os.BuildNumber -ge 19041) ("{0} build {1}" -f $os.Caption, $os.BuildNumber) 'Cần Windows 10 2004+ / 11'
    Add-Row 'Quyền Admin' (Test-Admin) '' 'Chạy ArtexToolkit.cmd'
    $cs = Get-CimInstance Win32_ComputerSystem; $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
    Add-Row 'Ảo hoá CPU' ([bool]($cs.HypervisorPresent -or $cpu.VirtualizationFirmwareEnabled)) '' 'Bật VT-x/AMD-V trong BIOS'
    $ram = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
    Add-Row 'RAM' $(if ($ram -ge 8) { $true } else { $null }) "$ram GB" 'Khuyến nghị >= 8 GB'
    $free = [math]::Round((Get-PSDrive ($env:SystemDrive.TrimEnd(':'))).Free / 1GB, 1)
    Add-Row "Ổ $env:SystemDrive trống" $(if ($free -ge 25) { $true } else { $false }) "$free GB" 'Cần >= 25 GB'
    Add-Row 'Internet github.com' (Test-Url 'https://github.com' 8) '' 'Kiểm tra mạng/proxy'
    Add-Row 'Internet Docker Hub' (Test-Url 'https://registry-1.docker.io/v2/' 8) '' 'Kiểm tra mạng/proxy'
    Add-Row 'winget' $(if (Test-Winget) { $true } else { $null }) '' 'Không bắt buộc (toolkit tải trực tiếp)'
    Add-Row 'Git' ([bool](Get-GitExe)) ([string](Get-GitExe)) 'Mục 1 sẽ cài'
    Add-Row 'WSL2' (Test-WslReady) '' 'Mục 1 sẽ bật (cần khởi động lại)'
    Add-Row 'Docker Desktop' ([bool](Get-DockerExe)) ([string](Get-DockerExe)) 'Mục 1 sẽ cài'
    $eng = Test-DockerEngine
    Add-Row 'Docker Engine chạy' $eng '' 'Mở Docker Desktop / mục 3'
    if ($eng) { $cv = Get-ComposeVersion; Add-Row 'Docker Compose >= 2.24' ([bool]($cv -and $cv -ge [version]'2.24')) ([string]$cv) 'Cập nhật Docker Desktop' }
    Add-Row 'Workspace' ([bool]($cfg.WorkspaceRoot -and (Test-Path $cfg.WorkspaceRoot))) ([string]$cfg.WorkspaceRoot) 'Mục 1 hoặc mục 14'
    $repo = if ($cfg.WorkspaceRoot) { Get-RepoDir } else { '' }
    $hasRepo = [bool]($repo -and (Test-Path (Join-Path $repo 'windows\compose.windows.yml')))
    $head = ''
    if ($hasRepo -and (Get-GitExe) -and (Test-Path (Join-Path $repo '.git'))) { $head = [string](Get-NativeOutput (Get-GitExe) @('-C', $repo, 'log', '-1', '--format=%h %s')) }
    Add-Row "Repo $($cfg.Branch)" $hasRepo $head 'Mục 1'
    Add-Row 'File .env' ([bool]($repo -and (Test-Path (Join-Path $repo '.env')))) '' 'Mục 1'
    if ($eng -and $hasRepo) {
        $svc = Get-RunningServices
        foreach ($s in @('postgres', 'artex', 'operator')) { Add-Row "Service $s" ($svc -contains $s) '' 'Mục 3' }
        Add-Row 'Juice Shop :5000' $(if (Test-PortListening 5000) { $true } else { $null }) '' 'Mục 3 (bật lab) nếu cần'
    }
    foreach ($p in @(8787, 8788)) {
        $busy = Test-PortListening $p
        Add-Row "Cổng $p" $(if ($busy) { $null } else { $true }) $(if ($busy) { 'đang được dùng (ARTEX hoặc chương trình khác)' } else { 'trống' }) 'Nếu không phải ARTEX: tắt chương trình chiếm cổng'
    }
    $rows | Format-Table -AutoSize -Wrap | Out-String -Width 220 | Write-Host
    foreach ($r in $rows) { Write-Log 'CHECK' ("{0} = {1} {2}" -f $r.Kiem_tra, $r.Trang_thai, $r.Chi_tiet) }
    Say "Toolkit $($Script:ToolkitVersion) | cấu hình: $($Script:ConfigFile) | log: $($Script:LogFile)"
}

# ------------------------------------------------------------------ 3/4/5 stack
function Start-Stack {
    param([switch]$Build)
    Update-PathEnv
    if (-not (Wait-DockerEngine 300)) { throw 'Docker Engine chưa chạy.' }
    $labDefault = -not (Test-PortListening 5000)
    # -Action start/update must not stop on a question: take the default answer.
    $lab = if ($Action -or $Resume) { $labDefault } else { Confirm-Choice 'Bật kèm lab Juice Shop (cổng 5000)?' $labDefault }
    $a = @('up', '-d')
    if ($Build) { $a += '--build' }
    if ((Invoke-Compose $a) -ne 0) { throw 'docker compose up thất bại.' }
    if ($lab) { [void](Invoke-Compose @('up', '-d', 'juice-shop') -Lab) }
    Say 'Đang chờ web ARTEX...'
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while (-not (Test-Url "$($Script:WebUrl)/" 5)) {
        if ($sw.Elapsed.TotalSeconds -gt 180) { throw 'Web chưa phản hồi sau 3 phút; xem mục Logs.' }
        Start-Sleep -Seconds 5
    }
    Say "ARTEX đang chạy: $($Script:WebUrl)" 'OK'
}

function Stop-Stack {
    Say 'Dừng proxy đang chạy (nếu có) rồi dừng các container (dữ liệu được giữ nguyên)...'
    if ((Get-RunningServices) -contains 'operator') { [void](Invoke-Operator @('stop')) }
    [void](Invoke-Compose @('stop') -Lab)
    Say 'Đã dừng.' 'OK'
}

# ------------------------------------------------------------------ 6. projects
function Invoke-Projects {
    Assert-StackRunning
    while ($true) {
        Write-Host ''
        Say '==== PROJECT (phạm vi được phép crawl) ====' 'STEP'
        Write-Host 'Project = mục tiêu đã được duyệt: origin + method + các đường dẫn POST được phép (vd. login).'
        [void](Invoke-Operator @('project-list'))
        Write-Host '  a) Thêm / sửa project    r) Xoá project    0) Quay lại'
        $c = Read-Host 'Chọn'
        switch ($c) {
            'a' {
                $id = Read-Value 'Project ID' 'PRJ-001' $Script:IdentRe 'Chỉ chữ, số, _ và -'
                $target = Read-Value 'Target origin (không có path)' 'http://host.docker.internal:5000' '^https?://[^/\s?#]+/?$' 'Ví dụ http://host.docker.internal:5000 hoặc https://app.example.com'
                Write-Host '  Lưu ý: app chạy trên máy Windows này phải dùng host.docker.internal thay cho localhost.' -ForegroundColor DarkGray
                Write-Host ''
                Write-Host '  ĐƯỜNG DẪN POST ĐƯỢC PHÉP: proxy chỉ cho GET/HEAD đi qua, mọi POST đều bị chặn,' -ForegroundColor Yellow
                Write-Host '  trừ các đường dẫn bạn liệt kê ở đây. Ít nhất phải có đường dẫn ĐĂNG NHẬP,' -ForegroundColor Yellow
                Write-Host '  nếu không agent không đăng nhập được. Juice Shop: /rest/user/login' -ForegroundColor Yellow
                Write-Host '  Nhiều đường dẫn thì cách nhau dấu phẩy, vd: /rest/user/login,/api/search' -ForegroundColor DarkGray
                $postDefault = if ($target.TrimEnd('/') -eq 'http://host.docker.internal:5000') { '/rest/user/login' } else { '' }
                $postPrompt = if ($postDefault) { "Đường dẫn POST được phép [$postDefault]" } else { 'Đường dẫn POST được phép (Enter = không cho POST nào)' }
                $posts = Read-Host $postPrompt
                if (-not $posts.Trim()) { $posts = $postDefault }
                if (-not $posts.Trim()) { Say '  Không có đường dẫn POST nào: agent sẽ KHÔNG đăng nhập được nếu form login dùng POST.' 'WARN' }
                $a = @('project-add', '--id', $id, '--target', $target)
                foreach ($p in ($posts -split ',')) { $p = $p.Trim(); if ($p) { $a += @('--post-path', $p) } }
                Write-Host ''
                Write-Host '  CHÍNH SÁCH GHI: read_only (mặc định) = chỉ GET/HEAD + các POST ở trên; PUT/PATCH/DELETE bị chặn.' -ForegroundColor Yellow
                Write-Host '  lab_full = cho MỌI method trên MỌI đường dẫn của target (crawl đủ API ghi, BOLA/BFLA).' -ForegroundColor Yellow
                Write-Host '  Chỉ dùng cho lab dựng riêng, reset được: crawler sẽ tạo/sửa/xoá dữ liệu thật trên target.' -ForegroundColor Yellow
                if (Confirm-Choice 'Bật lab_full cho project này?' $false) {
                    if (Enable-LabWrites) { $a += @('--write-policy', 'lab_full') }
                    else { Say '  Giữ read_only.' 'WARN' }
                }
                if ((Invoke-Operator $a) -eq 0) { Say "Đã lưu project $id" 'OK' } else { Say 'Không lưu được project (xem lỗi phía trên).' 'FAIL' }
            }
            'r' {
                $id = Read-Value 'Project ID cần xoá' '' $Script:IdentRe
                if (Confirm-Choice "Xoá project $id?" $false) { [void](Invoke-Operator @('project-remove', '--id', $id)) }
            }
            '0' { return }
        }
    }
}

# ------------------------------------------------------------------ 7. proxy manager
function Start-ProxyBatch {
    Assert-StackRunning
    Say '==== TẠO PROXY (proxy manager V7) ====' 'STEP'
    Write-Host 'Mỗi tài khoản test có 1 proxy riêng (cổng 8081-8120) gắn tag account/role + chữ ký proof cho mọi request.'
    $json = Invoke-Operator @('project-list', '--json') -Capture
    $projects = $null
    try { $projects = ([string]($json -join '')) | ConvertFrom-Json } catch { }
    $ids = @(); if ($projects) { $ids = @($projects.PSObject.Properties.Name) }
    if (-not $ids) { throw 'Chưa có project nào. Dùng mục 6 để tạo project trước.' }
    Write-Host ('  Project hiện có: ' + ($ids -join ', '))
    $pid0 = Read-Value 'Project ID' $ids[0] $Script:IdentRe
    if ($ids -notcontains $pid0) { throw "Không có project $pid0." }
    $target = $projects.$pid0.target_url
    Say "  Target của $pid0 : $target"
    $n = [int](Read-Value 'Số tài khoản (1 hoặc 2)' '2' '^[12]$' 'Nhập 1 hoặc 2')
    $accts = @()
    for ($i = 1; $i -le $n; $i++) {
        Write-Host "  Tài khoản $i (nhập username/email đăng nhập thật để form tạo task tự điền; mật khẩu nhập trên web):"
        $tag = Read-Value '    Account (username/email đăng nhập hoặc tag)' $(if ($i -eq 1) { 'admin01' } else { 'user01' }) $Script:AccountRe 'Chữ, số và . @ + _ - (không dấu cách, không dấu :)'
        $role = Read-Value '    Role tag' $(if ($i -eq 1) { 'admin' } else { 'user' }) $Script:IdentRe 'Chỉ chữ, số, _ và -'
        $accts += "${tag}:${role}"
    }
    # @(): with one account (or two equal tags) Select-Object returns a single string, and
    # Set-StrictMode 2.0 throws "The property 'Count' cannot be found on this object".
    if (@($accts | ForEach-Object { $_.Split(':')[0] } | Select-Object -Unique).Count -ne $accts.Count) { throw 'Account tag bị trùng.' }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $log = "/opt/crawler-poc/logs/manager-$stamp.log"
    $cmd = "exec $($Script:OpPy) $($Script:OpCtl) proxy --project $pid0 --target $target " + (($accts | ForEach-Object { "--account $_" }) -join ' ') + " > $log 2>&1"
    Say '  Chạy proxy manager nền trong container operator (giữ chạy kể cả khi đóng toolkit)...'
    if ((Invoke-Compose @('exec', '-d', 'operator', 'sh', '-c', $cmd)) -ne 0) { throw 'Không khởi động được proxy manager.' }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $done = $false
    while ($sw.Elapsed.TotalSeconds -lt 60) {
        Start-Sleep -Seconds 2
        $out = Get-ComposeOutput @('exec', '-T', 'operator', 'cat', $log)
        $text = ($out -join "`n")
        if ($text -match 'Press Ctrl\+C') { $done = $true; break }
        if ($text -match 'Traceback|ERROR|Error:') { break }
    }
    # proxy_manager.py prints Linux paths of the operator container (e.g. "Session manifest:
    # /opt/crawler-poc/configs/sessions/<batch>/sessions.json"); they do not exist on Windows.
    $out | ForEach-Object {
        $l = [string]$_
        if ($l -match '^\s*Session manifest:\s*/') { $l += '   (đường dẫn TRONG container operator, không có trên Windows)' }
        Write-Host ('    | ' + $l) -ForegroundColor DarkGray; Write-Log 'OUT' $l
    }
    if (-not $done) { throw "Proxy manager chưa sẵn sàng; xem log trong container: $log" }
    $manDir = Join-Path (Get-Ws) 'manifests'
    Say 'Proxy đã chạy.' 'OK'
    Say "  File sessions.json để upload khi tạo task chỉ có sau khi register (mục 8), lưu tại: $manDir" 'OK'
    if (Confirm-Choice 'Register ngay và xuất sessions.json ra thư mục trên?' $true) { Invoke-Register }
    else { Say 'Bước tiếp: mục 8 (Register) để ARTEX nhận các session này và xuất file manifest.' 'OK' }
}

function Start-ProxyInteractive {
    Assert-StackRunning
    $repo = Get-RepoDir
    $args1 = (Get-ComposeArgs) + @('exec', 'operator', $Script:OpPy, $Script:OpCtl, 'proxy')
    $quoted = ($args1 | ForEach-Object { "'" + ($_ -replace "'", "''") + "'" }) -join ','
    $inner = "Set-Location '$repo'; `$host.UI.RawUI.WindowTitle='ARTEX proxy manager (Ctrl+C de dung)'; & '$(Get-DockerExe)' @($quoted)"
    Start-Process powershell.exe -ArgumentList @('-NoExit', '-NoProfile', '-Command', $inner) | Out-Null
    Say 'Đã mở cửa sổ proxy manager gốc (hỏi Project/Target/Account như bản Linux). Giữ cửa sổ mở trong lúc crawl.' 'OK'
}

function Show-OperatorStatus {
    Assert-StackRunning
    Say '==== TRẠNG THÁI PROXY / SESSION ====' 'STEP'
    [void](Invoke-Operator @('status'))
}

# ------------------------------------------------------------------ 8. register
function Invoke-Register {
    Assert-StackRunning
    Say '==== REGISTER SESSION VỚI ARTEX ====' 'STEP'
    Write-Host 'Register = kiểm tra danh tính từng proxy rồi ghi session + khoá proof vào kho của ARTEX (quyền 0600/0700).'
    [void](Invoke-Operator @('status'))
    $batch = Read-Value 'Batch cần register' 'latest' '^(latest|[A-Za-z0-9_-]{1,128})$'
    if ((Invoke-Operator @('register', '--batch', $batch)) -ne 0) { throw 'Register thất bại (xem lỗi phía trên).' }
    $man = Invoke-Operator @('manifest', '--batch', $batch) -Capture
    if ($Script:LastCode -ne 0 -or -not $man) { throw 'Không xuất được manifest.' }
    $text = ($man -join "`n")
    $obj = $text | ConvertFrom-Json
    $first = @($obj)[0]
    $name = '{0}_{1}_{2}.json' -f $first.project_id, (Get-Date -Format 'yyyyMMdd-HHmmss'), $first.session_id
    $dst = Join-Path (Join-Path (Get-Ws) 'manifests') $name
    [IO.File]::WriteAllText($dst, $text, (New-Object Text.UTF8Encoding($false)))
    Say "Manifest (không chứa khoá bí mật): $dst" 'OK'
    Start-Process explorer.exe -ArgumentList "/select,`"$dst`"" | Out-Null
    Say 'Bước tiếp: mục 9 (Hướng dẫn tạo task scan) và upload file manifest này.' 'OK'
}

# ------------------------------------------------------------------ 9. task guide
function Show-TaskGuide {
    Say '==== TẠO TASK SCAN (API Crawling) TRÊN WEB ARTEX ====' 'STEP'
    $latest = Get-ChildItem (Join-Path (Get-Ws) 'manifests') -Filter *.json -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
    @(
        "1. Mở $($Script:WebUrl) và đăng nhập (lần đầu: nhập setup token, tạo admin).",
        '2. Settings -> LLM: thêm cấu hình LLM (API key) nếu chưa có.',
        '3. Vào Tasks -> New task -> chọn "API Crawling" (Task mode).',
        '4. Description: mô tả ứng dụng/mục tiêu, ví dụ:',
        '     "Use the api-recon skill (BFS across the app, DFS inside flows). Crawl every menu',
        '      and page read-only, record each API (method + path) with evidence."',
        '5. "Registered session manifest": chọn file trong workspace\manifests:',
        ('     ' + $(if ($latest) { $latest.FullName } else { '(chưa có - chạy mục 7 rồi mục 8)' })),
        '6. Với từng tài khoản: "Login username" đã tự điền nếu ở mục 7 bạn nhập email/username thật',
        '   (nếu nhập tag như admin01 thì sửa lại); điền "Test password".',
        '7. Chọn LLM config chain, tick xác nhận được phép crawl -> Create.',
        '8. Mỗi tài khoản = 1 task. Theo dõi tiến độ, traffic (Traffic) và kết quả trong task.',
        'Lưu ý: giữ proxy chạy (mục 10 kiểm tra UP) trong suốt thời gian task chạy.'
    ) | ForEach-Object { Write-Host "  $_" }
    if (Confirm-Choice 'Mở web ARTEX và thư mục manifests ngay?' $true) {
        Start-Process $Script:WebUrl
        Start-Process explorer.exe (Join-Path (Get-Ws) 'manifests')
    }
}

# ------------------------------------------------------------------ 11. logs
function Show-Logs {
    Write-Host '  1) ARTEX (200 dòng cuối)   2) Operator   3) Proxy manager (container)   4) Postgres   5) Audit log toolkit'
    $c = Read-Host 'Chọn'
    switch ($c) {
        '1' { [void](Invoke-Compose @('logs', '--tail', '200', 'artex')) }
        '2' { [void](Invoke-Compose @('logs', '--tail', '200', 'operator')) }
        '3' { [void](Invoke-Operator @('logs')) }
        '4' { [void](Invoke-Compose @('logs', '--tail', '100', 'postgres')) }
        '5' { Start-Process notepad.exe $Script:LogFile }
    }
}

# ------------------------------------------------------------------ 12. update
function Invoke-Update {
    Say '==== CẬP NHẬT (git pull + build lại) ====' 'STEP'
    $git = Get-GitExe
    $repo = Get-RepoDir
    if (-not $git -or -not (Test-Path (Join-Path $repo '.git'))) { throw 'Repo không phải git clone; chạy mục 1.' }
    $branch = (Get-Config).Branch
    $dirty = Get-NativeOutput $git @('-C', $repo, 'status', '--porcelain', '--untracked-files=no')
    if ($dirty) { throw 'Repo có thay đổi cục bộ: không cập nhật để tránh ghi đè. Xem git status trong workspace\repo.' }
    Update-RepoBranch $git $repo $branch
    Switch-RepoBranch $git $repo $branch
    if ((Invoke-Native $git @('-C', $repo, 'merge', '--ff-only', "origin/$branch")) -ne 0) { throw 'Không fast-forward được: nhánh cục bộ đã lệch khỏi origin.' }
    Start-Stack -Build
}

# ------------------------------------------------------------------ 13. backup
function Invoke-Backup {
    Assert-StackRunning
    $dir = Join-Path (Get-Ws) ('backups\' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    Say "Sao lưu vào $dir" 'STEP'
    $proj = (Get-Config).ComposeProject
    Say '  1/2 Dump database Postgres (pg_dump)...'
    # No double quotes inside native arguments: Windows PowerShell 5.1 does not escape them.
    $dump = Get-ComposeOutput @('exec', '-T', 'postgres', 'sh', '-c', 'pg_dump -U $POSTGRES_USER $POSTGRES_DB')
    if ($Script:LastCode -ne 0) { throw 'pg_dump thất bại.' }
    [IO.File]::WriteAllLines((Join-Path $dir 'artex-db.sql'), [string[]]$dump, (New-Object Text.UTF8Encoding($false)))
    Say '  2/2 Nén volume dữ liệu ARTEX + operator (tar)...'
    foreach ($v in @('artex-data', 'artex-keys', 'operator-sessions')) {
        $code = Invoke-Native (Get-DockerExe) @('run', '--rm', '--entrypoint', $Script:OpPy, '-v', "${proj}_${v}:/src:ro", '-v', "${dir}:/backup", 'artex-operator:local', '-c', "import tarfile;t=tarfile.open('/backup/$v.tgz','w:gz');t.add('/src',arcname='.');t.close()")
        if ($code -ne 0) { Say "    Không sao lưu được $v" 'WARN' } else { Say "    OK $v.tgz" }
    }
    Say "Xong. Thư mục chứa khoá bí mật (artex-keys, artex-data): hãy bảo vệ $dir" 'OK'
}

# ------------------------------------------------------------------ 14. change workspace
function Move-Workspace {
    $cfg = Get-Config
    $old = $cfg.WorkspaceRoot
    Say "Workspace hiện tại: $old" 'STEP'
    Write-Host 'Dữ liệu bí mật (session, khoá proof, database) nằm trong Docker volume để giữ quyền 0600/0700;'
    Write-Host 'workspace chứa repo, manifests, backups, logs. Muốn đổi chỗ lưu volume: Docker Desktop -> Settings -> Resources -> Disk image location.'
    $new = Read-Value 'Đường dẫn workspace mới' '' '^[A-Za-z]:\\.+' 'Ví dụ D:\ARTEX-Workspace'
    $new = $new.TrimEnd('\')
    if ($old -and ($new -ieq $old)) { return }
    if (Test-Path $new) { if ((Get-ChildItem -Force $new | Measure-Object).Count -gt 0) { throw "$new không trống." } }
    if ($old -and (Test-Path $old)) {
        if (-not (Confirm-Choice "Dừng ARTEX rồi chuyển toàn bộ $old -> $new ?" $true)) { return }
        if (Test-DockerEngine) { Stop-Stack }
        $Script:LogFile = $null
        $parent = Split-Path $new -Parent
        if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        if ((Split-Path $old -Qualifier) -ieq (Split-Path $new -Qualifier)) {
            Move-Item -Path $old -Destination $new
        } else {
            # Move-Item cannot move a folder to another drive: copy, then delete the old one.
            Say "  Khác ổ đĩa: chép $old -> $new rồi xoá bản cũ..."
            Copy-Item -Path $old -Destination $new -Recurse -Force
            Remove-Item -Path $old -Recurse -Force
        }
    }
    $cfg.WorkspaceRoot = $new
    Initialize-Log (Join-Path $new 'logs')
    Save-Config
    if ($cfg.InstalledByToolkit.DefenderExclusion) {
        try { Remove-MpPreference -ExclusionPath $old; Add-MpPreference -ExclusionPath $new } catch { }
    }
    Say "Đã chuyển workspace sang $new. Dùng mục 3 để chạy lại ARTEX." 'OK'
}

# ------------------------------------------------------------------ 15. uninstall
function Invoke-Uninstall {
    $cfg = Get-Config
    Say '==== GỠ CÀI ĐẶT / TRẢ MÁY VỀ BAN ĐẦU ====' 'STEP'
    Write-Host '  1) Gỡ ARTEX: xoá containers, volumes (database, session, khoá), images do toolkit build'
    Write-Host '  2) = 1 + xoá workspace (repo, manifests, backups, logs)'
    Write-Host '  3) = 2 + gỡ phần mềm DO TOOLKIT CÀI (Docker Desktop / Git / WSL) + cấu hình toolkit'
    Write-Host '  0) Huỷ'
    $lvlText = (Read-Host 'Chọn mức').Trim()
    if ($lvlText -notin @('1', '2', '3')) { return }
    $lvl = [int]$lvlText
    $plan = @("Project Docker '$($cfg.ComposeProject)': containers postgres/artex/operator/juice-shop + volumes + images artex:local, artex-operator:local")
    if ($lvl -ge 2) { $plan += "Thư mục workspace: $($cfg.WorkspaceRoot)" }
    if ($lvl -eq 3) {
        $i = $cfg.InstalledByToolkit
        $plan += $(if ($i.DockerDesktop) { 'Gỡ Docker Desktop (toolkit đã cài)' } else { 'Docker Desktop: GIỮ (có sẵn trước toolkit)' })
        $plan += $(if ($i.Git) { 'Gỡ Git (toolkit đã cài)' } else { 'Git: GIỮ (có sẵn trước toolkit)' })
        $plan += $(if ($i.Wsl) { 'Gỡ WSL (toolkit đã bật) - cần khởi động lại' } else { 'WSL: GIỮ (có sẵn trước toolkit)' })
        if ($i.DefenderExclusion) { $plan += 'Xoá Defender exclusion của workspace' }
        $plan += "Cấu hình toolkit: $($Script:ConfigDir)"
    }
    Write-Host ''
    Write-Host 'Sẽ xoá:' -ForegroundColor Yellow
    $plan | ForEach-Object { Write-Host "   - $_" -ForegroundColor Yellow; Write-Log 'PLAN' $_ }
    $typed = Read-Host 'Gõ XOA (in hoa) để xác nhận'
    Write-Log 'ASK' "uninstall level $lvl confirm='$typed'"
    if ($typed -cne 'XOA') { Say 'Đã huỷ.' 'WARN'; return }

    $d = Get-DockerExe
    if ($d -and (Test-DockerEngine) -and (Test-Path (Join-Path (Get-RepoDir) 'windows\compose.windows.yml'))) {
        Say '[1] docker compose down -v --rmi local (containers, volumes, images)' 'STEP'
        [void](Invoke-Compose @('down', '-v', '--rmi', 'local', '--remove-orphans') -Lab)
        foreach ($img in @('artex:local', 'artex-operator:local', 'bkimminich/juice-shop:latest')) { [void](Invoke-Native $d @('image', 'rm', '-f', $img) -Quiet) }
        [void](Invoke-Native $d @('builder', 'prune', '-f') -Quiet)
    } elseif ($d -and (Test-DockerEngine)) {
        Say '[1] Không thấy repo: xoá theo tên project' 'STEP'
        $ids = Get-NativeOutput $d @('ps', '-aq', '--filter', "label=com.docker.compose.project=$($cfg.ComposeProject)")
        if ($ids) { [void](Invoke-Native $d (@('rm', '-f') + @($ids))) }
        $vols = Get-NativeOutput $d @('volume', 'ls', '-q', '--filter', "label=com.docker.compose.project=$($cfg.ComposeProject)")
        if ($vols) { [void](Invoke-Native $d (@('volume', 'rm', '-f') + @($vols))) }
        foreach ($img in @('artex:local', 'artex-operator:local')) { [void](Invoke-Native $d @('image', 'rm', '-f', $img) -Quiet) }
    } else {
        Say '[1] Docker không chạy: bỏ qua phần container/volume.' 'WARN'
    }

    if ($lvl -ge 2 -and $cfg.WorkspaceRoot -and (Test-Path $cfg.WorkspaceRoot)) {
        Say "[2] Xoá workspace $($cfg.WorkspaceRoot)" 'STEP'
        $Script:LogFile = $null
        Initialize-Log (Join-Path $Script:ConfigDir 'logs')
        Remove-Item -Recurse -Force $cfg.WorkspaceRoot
        $cfg.WorkspaceRoot = ''
        Save-Config
    }

    if ($lvl -eq 3) {
        $i = $cfg.InstalledByToolkit
        if ($i.DefenderExclusion) { try { Get-MpPreference | Select-Object -ExpandProperty ExclusionPath | Where-Object { $_ -like '*ARTEX*' } | ForEach-Object { Remove-MpPreference -ExclusionPath $_ } } catch { } }
        if ($i.DockerDesktop) {
            Say '[3] Gỡ Docker Desktop' 'STEP'
            Get-Process 'Docker Desktop' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
            $done = $false
            if (Test-Winget) { $done = ((Invoke-Native 'winget.exe' @('uninstall', '--id', 'Docker.DockerDesktop', '-e', '--silent', '--accept-source-agreements', '--disable-interactivity')) -eq 0) }
            $inst = 'C:\Program Files\Docker\Docker\Docker Desktop Installer.exe'
            if (-not $done -and (Test-Path $inst)) { [void](Invoke-Native $inst @('uninstall', '--quiet')) }
            $wsl = Join-Path $env:SystemRoot 'System32\wsl.exe'
            foreach ($dist in @('docker-desktop', 'docker-desktop-data')) { [void](Invoke-Native $wsl @('--unregister', $dist) -Quiet) }
        }
        if ($i.Git) {
            Say '[3] Gỡ Git' 'STEP'
            $done = $false
            if (Test-Winget) { $done = ((Invoke-Native 'winget.exe' @('uninstall', '--id', 'Git.Git', '-e', '--silent', '--accept-source-agreements', '--disable-interactivity')) -eq 0) }
            $unins = 'C:\Program Files\Git\unins000.exe'
            if (-not $done -and (Test-Path $unins)) { [void](Invoke-Native $unins @('/VERYSILENT', '/NORESTART')) }
        }
        if ($i.Wsl) {
            Say '[3] Gỡ WSL' 'STEP'
            $wsl = Join-Path $env:SystemRoot 'System32\wsl.exe'
            [void](Invoke-Native $wsl @('--uninstall'))
            [void](Invoke-Native 'dism.exe' @('/online', '/disable-feature', '/featurename:Microsoft-Windows-Subsystem-Linux', '/norestart'))
            [void](Invoke-Native 'dism.exe' @('/online', '/disable-feature', '/featurename:VirtualMachinePlatform', '/norestart'))
            Say '    Cần khởi động lại máy để hoàn tất gỡ WSL.' 'WARN'
        }
        Unregister-Resume
        $finalLog = $Script:LogFile
        Say "Gỡ xong. Log cuối cùng được chép ra Desktop." 'OK'
        try { Copy-Item $finalLog (Join-Path ([Environment]::GetFolderPath('Desktop')) 'ArtexToolkit-uninstall.log') -Force } catch { }
        $Script:LogFile = $null
        Remove-Item -Recurse -Force $Script:ConfigDir -ErrorAction SilentlyContinue
        $Script:Cfg = $null
        return
    }
    Say 'Gỡ xong.' 'OK'
}

# ------------------------------------------------------------------ purge sessions
function Invoke-PurgeSessions {
    Assert-StackRunning
    Write-Host 'Xoá mọi batch proxy, port ledger và session/khoá đã register trong ARTEX (task cũ dùng session đó sẽ không chạy tiếp).' -ForegroundColor Yellow
    if (-not (Confirm-Choice 'Tiếp tục?' $false)) { return }
    [void](Invoke-Operator @('purge'))
}

# ------------------------------------------------------------------ menu
# Next crawl step from the operator's real state (projects, proxies, registrations).
function Get-CrawlHint {
    try {
        $pl = [string]((Invoke-Operator @('project-list', '--json') -Capture) -join '')
        if (-not $pl -or $pl -eq '{}') { return 'chưa có project: chọn 6 để tạo (vd. PRJ-001 cho Juice Shop).' }
        $st = [string]((Invoke-Operator @('status', '--json') -Capture) -join '')
        # -InputObject + assignment: PS 5.1 would otherwise wrap the JSON array once more.
        $rows = @(); if ($st) { $parsed = ConvertFrom-Json -InputObject $st; $rows = @($parsed) }
        $last = if ($rows.Count) { $rows[$rows.Count - 1] } else { $null }
        if (-not $last -or -not $last.manager_running -or @($last.sessions | Where-Object { -not $_.proxy_alive }).Count) {
            return 'chưa có proxy đang chạy: chọn 7 để tạo proxy cho tài khoản test.'
        }
        if (@($last.sessions | Where-Object { -not $_.registered }).Count) {
            return 'proxy đang chạy nhưng chưa register: chọn 8 (register + xuất manifest).'
        }
        $man = Get-ChildItem (Join-Path (Get-Ws) 'manifests') -Filter "*_$($last.sessions[0].session_id).json" -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $man) { return 'đã register: chọn 8 để xuất file manifest (Enter = batch mới nhất).' }
        return "sẵn sàng: chọn 9, tạo task API Crawling trên web và upload $($man.Name)"
    } catch {
        return '6 project -> 7 proxy -> 8 register -> 9 tạo task scan.'
    }
}

function Show-Header {
    Clear-Host
    $cfg = Get-Config
    Update-PathEnv
    $docker = [bool](Get-DockerExe)
    $engine = $docker -and (Test-DockerEngine)
    $repoOk = [bool]($cfg.WorkspaceRoot -and (Test-Path (Join-Path (Get-RepoDir) 'windows\compose.windows.yml')))
    $svc = @(); if ($engine -and $repoOk) { $svc = Get-RunningServices }
    $mark = { param($b) if ($b) { 'OK ' } else { '-- ' } }
    $line = '=' * 93
    Write-Host $line -ForegroundColor Cyan
    Write-Host ("  ARTEX V7 WINDOWS TOOLKIT {0}   (nhánh {1})" -f $Script:ToolkitVersion, $cfg.Branch) -ForegroundColor Cyan
    Write-Host $line -ForegroundColor Cyan
    Write-Host ("  Workspace : {0}" -f $(if ($cfg.WorkspaceRoot) { $cfg.WorkspaceRoot } else { '(chưa có - chọn 1)' }))
    Write-Host ("  Máy    : Git {0}  Docker {1}  Engine {2}  Repo {3}" -f (& $mark (Get-GitExe)), (& $mark $docker), (& $mark $engine), (& $mark $repoOk))
    Write-Host ("  Dịch vụ: ARTEX {0}  Operator {1}  Postgres {2}  JuiceShop {3}" -f (& $mark ($svc -contains 'artex')), (& $mark ($svc -contains 'operator')), (& $mark ($svc -contains 'postgres')), (& $mark (Test-PortListening 5000)))
    if ($Script:LogFile) { Write-Host ("  Audit log: {0}" -f $Script:LogFile) -ForegroundColor DarkGray }
    if ($cfg.Phase -like 'after-*-reboot') { Write-Host '  * Đang chờ tiếp tục cài đặt sau khởi động lại: chọn 1.' -ForegroundColor Yellow }
    $installed = $engine -and $repoOk
    $running = ($svc -contains 'artex') -and ($svc -contains 'operator')
    $hint = if (-not $installed) { 'Máy chưa cài: chọn 1 để cài tự động toàn bộ.' }
            elseif (-not $running) { 'Đã cài nhưng ARTEX đang tắt: chọn 3 để khởi động.' }
            else { Get-CrawlHint }
    Write-Host ('-' * 93)
    Write-Host "  BƯỚC TIẾP THEO: $hint" -ForegroundColor Green
    Write-Host ('-' * 93)
}

function Show-Menu {
    # Two columns, one item per line. A line starting with '#' is a group title.
    $left = @(
        '#CÀI ĐẶT',
        ' 1|Cài tự động toàn bộ / tiếp tục cài',
        ' 2|Kiểm tra môi trường',
        '#CHẠY ARTEX',
        ' 3|Khởi động ARTEX',
        ' 4|Dừng ARTEX (giữ dữ liệu)',
        ' 5|Mở web + xem setup token',
        '#BẢO TRÌ',
        '11|Xem logs',
        '12|Cập nhật code + build lại',
        '13|Sao lưu',
        '14|Đổi vị trí workspace'
    )
    $right = @(
        '#CRAWL (làm theo thứ tự 6 > 7 > 8 > 9)',
        ' 6|Project: phạm vi được phép',
        ' 7|Tạo proxy cho tài khoản test',
        ' 8|Register + xuất file manifest',
        ' 9|Hướng dẫn tạo task trên web',
        '10|Trạng thái proxy / session',
        '17|Proxy manager gốc (cửa sổ riêng)',
        '18|Dừng tất cả proxy',
        '#GỠ BỎ',
        '16|Xoá mọi session/proxy đã tạo',
        '15|Gỡ cài đặt / trả máy về ban đầu',
        ' 0|Thoát'
    )
    $rows = [Math]::Max($left.Count, $right.Count)
    for ($i = 0; $i -lt $rows; $i++) {
        foreach ($side in 0, 1) {
            $item = if ($side -eq 0) { if ($i -lt $left.Count) { $left[$i] } else { '' } } else { if ($i -lt $right.Count) { $right[$i] } else { '' } }
            $nl = ($side -eq 1)
            if (-not $item) { Write-Host (' ' * 46) -NoNewline:(-not $nl); continue }
            if ($item.StartsWith('#')) {
                Write-Host ('  ' + $item.Substring(1)).PadRight(46) -ForegroundColor Cyan -NoNewline:(-not $nl)
            } else {
                $no, $text = $item.Split('|', 2)
                Write-Host ('  ' + $no + ') ') -ForegroundColor Yellow -NoNewline
                Write-Host $text.PadRight(40) -NoNewline:(-not $nl)
            }
        }
    }
    Write-Host '---------------------------------------------------------------------------------------------'
}

function Invoke-MenuAction {
    param([string]$Choice)
    Write-Log 'MENU' "choice=$Choice"
    $needWs = @('3', '4', '5', '6', '7', '8', '9', '10', '11', '12', '13', '16', '17', '18')
    if ($needWs -contains $Choice -and -not (Get-Ws)) { throw 'Chưa có workspace/cài đặt: chọn 1 trước.' }
    switch ($Choice) {
        '1'  { Invoke-FullInstall }
        '2'  { Invoke-Doctor }
        '3'  { Start-Stack }
        '4'  { Stop-Stack }
        '5'  { Show-SetupToken; Start-Process $Script:WebUrl }
        '6'  { Invoke-Projects }
        '7'  { Start-ProxyBatch }
        '8'  { Invoke-Register }
        '9'  { Show-TaskGuide }
        '10' { Show-OperatorStatus }
        '11' { Show-Logs }
        '12' { Invoke-Update }
        '13' { Invoke-Backup }
        '14' { Move-Workspace }
        '15' { Invoke-Uninstall }
        '16' { Invoke-PurgeSessions }
        '17' { Start-ProxyInteractive }
        '18' { Assert-StackRunning; [void](Invoke-Operator @('stop')) }
        default { Write-Host 'Lựa chọn không hợp lệ.' -ForegroundColor Yellow }
    }
}

# ------------------------------------------------------------------ main
$cfg0 = Get-Config
if ($Workspace -and -not $cfg0.WorkspaceRoot) { $cfg0.WorkspaceRoot = $Workspace.TrimEnd('\') }
if ($cfg0.WorkspaceRoot) { Initialize-Log (Join-Path $cfg0.WorkspaceRoot 'logs') } else { Initialize-Log (Join-Path $Script:ConfigDir 'logs') }
Write-Log 'INFO' ("==== toolkit {0} start user={1} action='{2}' resume={3} ====" -f $Script:ToolkitVersion, $env:USERNAME, $Action, [bool]$Resume)
if ($Script:FontResult) { Write-Log 'INFO' "console font: $($Script:FontResult)" }
Update-PathEnv

if ($Resume -or $Action) {
    $map = @{ install = '1'; doctor = '2'; start = '3'; stop = '4'; status = '10'; update = '12'; uninstall = '15' }
    $a = if ($Resume) { 'install' } else { $Action.ToLower() }
    if (-not $map.ContainsKey($a)) { Write-Host "Action không hợp lệ: $a (install|doctor|start|stop|status|update|uninstall)" -ForegroundColor Red; exit 2 }
    try { Invoke-MenuAction $map[$a] } catch { Say ('LỖI: ' + $_.Exception.Message) 'FAIL' }
    # A UAC relaunch opened a new window that would close at once: let the user read it.
    if ($Resume -or $Elevated) { Pause-Menu }
    if ($Script:StepFailed) { exit 1 }
    exit 0
}

while ($true) {
    Show-Header
    Show-Menu
    $choice = (Read-Host 'Chọn').Trim()
    if ($choice -eq '0') { Write-Log 'INFO' 'exit'; break }
    try { Invoke-MenuAction $choice }
    catch { Say ('LỖI: ' + $_.Exception.Message) 'FAIL'; Say "Chi tiết trong log: $($Script:LogFile)" 'FAIL' }
    Pause-Menu
}
