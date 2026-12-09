@echo off
cd /d "%~dp0"
set /p CF_TOKEN=<data\tunnel_token
echo Starting Cloudflare Tunnel for https://muse.lamsongnt.click ...
bin\cloudflared.exe tunnel run --token %CF_TOKEN%
pause
