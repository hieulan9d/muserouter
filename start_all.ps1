# Unified startup & watchdog for MuseRouter Gateway + Cloudflare Tunnel (optional system-wide NordVPN via -UseVpn)
param(
    [switch]$UseVpn = $false,
    [string]$VpnCountry = "United States"
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$LogDir = Join-Path $Root "data\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$MainLog = Join-Path $LogDir "autostart.log"

function Write-Log($msg) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $msg"
    Write-Host $line
    Add-Content -Path $MainLog -Value $line -Encoding UTF8
}

Write-Log "=== MuseRouter All-in-One Startup ==="

# 1. Optional system-wide NordVPN connect (disabled by default; accounts use SOCKS5 proxies)
$NordExe = "C:\Program Files\NordVPN\nordvpn.exe"
if ($UseVpn) {
    if (Test-Path $NordExe) {
        Write-Log "Connecting NordVPN to '$VpnCountry'..."
        Start-Process -FilePath $NordExe -ArgumentList @("-c", "-g", $VpnCountry) -WindowStyle Minimized
        $connected = $false
        for ($i = 0; $i -lt 15; $i++) {
            Start-Sleep -Seconds 3
            try {
                $country = (Invoke-RestMethod -Uri "https://ipinfo.io/country" -TimeoutSec 4).Trim()
                Write-Log "Current exit country: $country"
                if ($country -eq "US") {
                    $connected = $true
                    break
                }
            } catch {
                Write-Log "Waiting for VPN network... ($($i + 1)/15)"
            }
        }
        if ($connected) {
            Write-Log "NordVPN connected to US."
        } else {
            Write-Log "Warning: Could not confirm US exit IP within 45s; continuing startup."
        }
    } else {
        Write-Log "NordVPN not found at $NordExe; skipping VPN step."
    }
} else {
    Write-Log "System-wide NordVPN auto-connect is disabled (using per-account SOCKS5 proxies)."
}

# Helper to check if port 18610 is already listening
function Test-GatewayListening {
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $iar = $c.BeginConnect("127.0.0.1", 18610, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(500, $false)
        if ($ok) { $c.EndConnect($iar) }
        $c.Close()
        return $ok
    } catch {
        return $false
    }
}

$PythonExe = Join-Path $Root ".venv\Scripts\python.exe"
$CfExe = Join-Path $Root "bin\cloudflared.exe"
$TokenFile = Join-Path $Root "data\tunnel_token"

$gwProc = $null
$cfProc = $null

function Ensure-Gateway {
    if ($script:gwProc -and -not $script:gwProc.HasExited) { return }
    if (Test-GatewayListening) {
        Write-Log "MuseRouter gateway already listening on 127.0.0.1:18610."
        return
    }
    if (!(Test-Path $PythonExe)) {
        Write-Log "ERROR: $PythonExe not found."
        return
    }
    Write-Log "Starting MuseRouter gateway..."
    $gwOut = Join-Path $LogDir "gateway.log"
    $gwErr = Join-Path $LogDir "gateway.err.log"
    $script:gwProc = Start-Process -FilePath $PythonExe `
        -ArgumentList @("-m", "muse2api") `
        -WorkingDirectory $Root `
        -RedirectStandardOutput $gwOut `
        -RedirectStandardError $gwErr `
        -WindowStyle Hidden `
        -PassThru
    Write-Log "MuseRouter started (PID=$($script:gwProc.Id))."
}

function Ensure-Tunnel {
    if ($script:cfProc -and -not $script:cfProc.HasExited) { return }
    $existing = Get-CimInstance Win32_Process -Filter "Name = 'cloudflared.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -eq $CfExe -or $_.CommandLine -like "*$CfExe*" }
    if ($existing) {
        Write-Log "muserouter cloudflared already running (PID=$($existing[0].ProcessId))."
        return
    }
    if (!(Test-Path $CfExe) -or !(Test-Path $TokenFile)) {
        Write-Log "cloudflared.exe or data\tunnel_token missing; skipping tunnel."
        return
    }
    $tok = (Get-Content $TokenFile -Raw).Trim()
    if (!$tok) {
        Write-Log "data\tunnel_token is empty; skipping tunnel."
        return
    }
    Write-Log "Starting Cloudflare Tunnel..."
    $cfOut = Join-Path $LogDir "tunnel.log"
    $cfErr = Join-Path $LogDir "tunnel.err.log"
    $script:cfProc = Start-Process -FilePath $CfExe `
        -ArgumentList @("tunnel", "run", "--token", $tok) `
        -WorkingDirectory $Root `
        -RedirectStandardOutput $cfOut `
        -RedirectStandardError $cfErr `
        -WindowStyle Hidden `
        -PassThru
    Write-Log "Cloudflare Tunnel started (PID=$($script:cfProc.Id))."
}

Ensure-Gateway
Start-Sleep -Seconds 3
Ensure-Tunnel

Write-Log "Watchdog active (checking every 30s). Close this window to stop watchdog."
while ($true) {
    Start-Sleep -Seconds 30
    Ensure-Gateway
    Ensure-Tunnel
}
