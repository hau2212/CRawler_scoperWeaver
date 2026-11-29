@echo off
rem MythCrawl installer - double-click to open the menu (runs install.ps1 next to this file)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
if errorlevel 1 pause
