@echo off
rem ARTEX V7 Windows Toolkit launcher: double-click to run.
rem Runs ArtexToolkit.ps1 with a per-process execution policy bypass; the script asks for
rem Administrator rights itself (UAC prompt).
chcp 65001 >nul 2>&1
set "PS1=%~dp0ArtexToolkit.ps1"
if not exist "%PS1%" (
  echo [ArtexToolkit] Khong tim thay "%PS1%". Giu file .cmd va .ps1 trong cung thu muc.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %*
