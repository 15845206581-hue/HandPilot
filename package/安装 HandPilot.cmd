@echo off
chcp 65001 >nul
title 安装 HandPilot
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-HandPilot.ps1"
echo.
pause
