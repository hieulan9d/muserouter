# Muse Studio (Infinite Canvas) Launcher — Port 18620
# Starts the customized Infinite Canvas server without interfering with MuseRouter (Port 18610)
param(
    [int]$Port = $(if ($env:MUSE_STUDIO_PORT) { [int]$env:MUSE_STUDIO_PORT } else { 18620 }),
    [string]$BindHost = $(if ($env:MUSE_STUDIO_HOST) { $env:MUSE_STUDIO_HOST } else { "127.0.0.1" }),
    [string]$DataDir = $(if ($env:MUSE_STUDIO_DATA_DIR) { $env:MUSE_STUDIO_DATA_DIR } else { "" }),
    [switch]$NoBrowser,
    [switch]$RegularTab
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if ([string]::IsNullOrWhiteSpace($DataDir)) {
    $DataDir = Join-Path $Root "studio\projects"
}
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

$CliEntry = Join-Path $Root "studio\infinite_canvas\apps\cli\dist\index.js"
$StudioUrl = "http://${BindHost}:${Port}"
$HealthUrl = "${StudioUrl}/health"

# Determine MuseRouter gateway host/port from MUSE2API_URL or default 127.0.0.1:18610
$GatewayUrl = if ($env:MUSE2API_URL) { $env:MUSE2API_URL } else { "http://127.0.0.1:18610" }
$GatewayHost = "127.0.0.1"
$GatewayPort = 18610
try {
    $gwUri = [System.Uri]$GatewayUrl
    if ($gwUri.Host) { $GatewayHost = $gwUri.Host }
    if ($gwUri.Port -gt 0) { $GatewayPort = $gwUri.Port }
} catch {
    # Keep defaults
}

function Test-TcpPort {
    param(
        [string]$TargetHost,
        [int]$TargetPort,
        [int]$TimeoutMs = 500
    )
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect($TargetHost, $TargetPort, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if ($ok) { $client.EndConnect($iar) }
        $client.Close()
        return $ok
    } catch {
        return $false
    }
}

function Test-StudioHealth {
    param([string]$Url)
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400)
    } catch {
        return $false
    }
}

function Open-StudioBrowser {
    param([string]$Url)

    if (-not $RegularTab) {
        $browserCandidates = @(
            "$env:ProgramFiles (x86)\Microsoft\Edge\Application\msedge.exe",
            "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
            "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
            "$env:ProgramFiles (x86)\Google\Chrome\Application\chrome.exe",
            "$env:LocalAppData\Google\Chrome\Application\chrome.exe"
        )
        foreach ($exe in $browserCandidates) {
            if ($exe -and (Test-Path $exe)) {
                Write-Host "[Muse Studio] Opening app window via $(Split-Path -Leaf $exe): $Url" -ForegroundColor Cyan
                Start-Process -FilePath $exe -ArgumentList @("--app=$Url", "--new-window") | Out-Null
                return
            }
        }
    }

    Write-Host "[Muse Studio] Opening in default browser: $Url" -ForegroundColor Cyan
    Start-Process $Url | Out-Null
}

Write-Host "==================================================" -ForegroundColor DarkCyan
Write-Host "  Muse Studio — Infinite Canvas Launcher" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor DarkCyan

# 1. Check MuseRouter gateway (port 18610) — informational only, never kills or modifies it
if (Test-TcpPort -TargetHost $GatewayHost -TargetPort $GatewayPort) {
    Write-Host "[OK] MuseRouter gateway detected at $GatewayUrl" -ForegroundColor Green
} else {
    Write-Host "[WARN] MuseRouter gateway is NOT listening at $GatewayUrl" -ForegroundColor Yellow
    Write-Host "       Start MuseRouter first (e.g. run start_all.bat) for AI generation & chat." -ForegroundColor Yellow
}

# 2. Check if Muse Studio is already running on target port
if (Test-TcpPort -TargetHost $BindHost -TargetPort $Port) {
    Write-Host "[OK] Muse Studio is already running at $StudioUrl" -ForegroundColor Green
    if (-not $NoBrowser) {
        Open-StudioBrowser -Url $StudioUrl
    }
    exit 0
}

# 3. Verify Node.js and built Infinite Canvas CLI
$NodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $NodeCmd) {
    Write-Host "[ERROR] Node.js (node) not found in PATH. Please install Node.js >= 20." -ForegroundColor Red
    exit 1
}
$NodeExe = $NodeCmd.Source

if (!(Test-Path $CliEntry)) {
    Write-Host "[ERROR] Built Infinite Canvas CLI not found: $CliEntry" -ForegroundColor Red
    Write-Host "        Run 'pnpm build:cli' inside d:\muserouter\studio\infinite_canvas first." -ForegroundColor Red
    exit 1
}

# 4. Launch Infinite Canvas CLI server
$embeddedPython = Join-Path $Root "python\python.exe"
if (!$env:MUSE_PYTHON_PATH -and (Test-Path -LiteralPath $embeddedPython)) {
    $env:MUSE_PYTHON_PATH = $embeddedPython
}
Write-Host "[INFO] Starting Muse Studio (Infinite Canvas) on $StudioUrl ..." -ForegroundColor White
Write-Host "[INFO] Data directory: $DataDir" -ForegroundColor Gray

$studioProc = Start-Process -FilePath $NodeExe `
    -ArgumentList @($CliEntry, "serve", "--port", "$Port", "--data-dir", $DataDir) `
    -WorkingDirectory $Root `
    -NoNewWindow `
    -PassThru

# 5. Wait for server /health to respond, then open browser
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    if ($studioProc.HasExited) {
        Write-Host "[ERROR] Muse Studio exited unexpectedly (exit code $($studioProc.ExitCode))." -ForegroundColor Red
        exit $studioProc.ExitCode
    }
    if (Test-StudioHealth -Url $HealthUrl) {
        $ready = $true
        break
    }
    Start-Sleep -Milliseconds 500
}

if ($ready) {
    Write-Host "[OK] Muse Studio is ready at $StudioUrl (PID=$($studioProc.Id))" -ForegroundColor Green
    Write-Host "[OK] Built-in HTTP MCP endpoint: ${StudioUrl}/mcp" -ForegroundColor Cyan
    if (-not $NoBrowser) {
        Open-StudioBrowser -Url $StudioUrl
    }
} else {
    Write-Host "[WARN] Muse Studio did not respond within 15s; opening $StudioUrl anyway..." -ForegroundColor Yellow
    if (-not $NoBrowser) {
        Open-StudioBrowser -Url $StudioUrl
    }
}

Write-Host "[INFO] Press Ctrl+C or close this window to stop Muse Studio." -ForegroundColor Gray
try {
    $studioProc.WaitForExit()
} finally {
    if ($studioProc -and -not $studioProc.HasExited) {
        Stop-Process -Id $studioProc.Id -Force -ErrorAction SilentlyContinue
    }
}
