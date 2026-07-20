@echo off
chcp 65001 >nul
title 卸载 HandPilot
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Uninstall-HandPilot.ps1"
echo.
pause
