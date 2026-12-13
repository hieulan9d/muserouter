@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY_EXE="
if exist "C:\AI\full studio\voice-studio\.venv\Scripts\python.exe" (
    set "PY_EXE=C:\AI\full studio\voice-studio\.venv\Scripts\python.exe"
) else (
    where py >nul 2>nul
    if not errorlevel 1 (
        set "PY_EXE=py -3"
    ) else (
        set "PY_EXE=python"
    )
)

echo ============================================================
echo   AI FULL STUDIO - V52 SWARM 3D FILM OFFICE
echo   Mo giao dien tai: http://127.0.0.1:8787
echo ============================================================

start "" cmd /c "timeout /t 1 /nobreak >nul & start http://127.0.0.1:8787"
%PY_EXE% swarm_office_server.py --port 8787

endlocal
