@echo off
rem Double-click to install gx3-mcp. Options are passed on, e.g.  install.cmd -AllowPlcWrite  /  install.cmd -Uninstall
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
