@echo off
rem ============================================================
rem  VRM 0.x -> 1.0 converter - local web UI launcher
rem  Opens http://127.0.0.1:8765 in your browser.
rem  Custom port:  webui.bat --port 9000
rem ============================================================
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo ERROR: python not found in PATH. Install Python 3.10+ first.
    pause
    exit /b 1
)
python -u "%~dp0scripts\webui.py" %*
endlocal & exit /b %errorlevel%
