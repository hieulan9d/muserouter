@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title MuseRouter — AI Gateway

echo ==============================================================================
echo   MUSEROUTER — COMMERCIAL AI GATEWAY
echo ==============================================================================
echo.

:: 1. Ensure .env exists (copy from .env.example on first run)
if not exist ".env" (
    if exist ".env.example" (
        copy /y ".env.example" ".env" >nul
        echo [INFO] Created .env from .env.example.
    )
)

:: 2. If MuseRouter is already running on 127.0.0.1:18610, just open the Dashboard
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:18610/healthz' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if %errorlevel% equ 0 (
    echo [OK] MuseRouter is already running. Opening Dashboard...
    start "" "http://127.0.0.1:18610/dashboard"
    timeout /t 2 /nobreak >nul
    exit /b 0
)

:: 3. Locate bundled Python Portable (fallback to .venv or system python)
set "PY=%~dp0python\python.exe"
if not exist "%PY%" (
    if exist "%~dp0.venv\Scripts\python.exe" (
        set "PY=%~dp0.venv\Scripts\python.exe"
    ) else (
        set "PY=python"
    )
)

:: 4. Set PYTHONPATH to compiled app package
set "PYTHONPATH=%~dp0app"

echo [*] Starting MuseRouter server on http://127.0.0.1:18610 ...
echo [*] Dashboard will open automatically once ready.
echo [*] Keep this window open while using MuseRouter (Ctrl+C to stop).
echo.

:: 5. Background helper: wait for /healthz then open Dashboard in default browser
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "$deadline = (Get-Date).AddSeconds(30); while ((Get-Date) -lt $deadline) { try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:18610/healthz' -TimeoutSec 2; if ($r.StatusCode -eq 200) { Start-Process 'http://127.0.0.1:18610/dashboard'; break } } catch {} Start-Sleep -Milliseconds 500 }"

:: 6. Run MuseRouter server
"%PY%" -m muse2api
set "EXIT_CODE=%errorlevel%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] MuseRouter exited with code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
