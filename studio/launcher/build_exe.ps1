# Build d:\muserouter\musestudio.exe from MuseStudioLauncher.cs with the Infinite Canvas icon
$ErrorActionPreference = "Stop"

$LauncherDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$StudioDir = Split-Path -Parent $LauncherDir
$RootDir = Split-Path -Parent $StudioDir

$CscExe = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (!(Test-Path $CscExe)) {
    throw "C# compiler not found at $CscExe"
}

$SourceCs = Join-Path $LauncherDir "MuseStudioLauncher.cs"
$IconPath = Join-Path $StudioDir "assets\musestudio.ico"
$OutExe = Join-Path $RootDir "musestudio.exe"

if (!(Test-Path $SourceCs)) { throw "Missing source: $SourceCs" }
if (!(Test-Path $IconPath)) { throw "Missing icon: $IconPath" }

Write-Host "[build_exe] Compiling $OutExe ..." -ForegroundColor Cyan
& $CscExe `
    /nologo `
    /optimize+ `
    /target:winexe `
    /platform:anycpu `
    /win32icon:"$IconPath" `
    /r:System.dll `
    /r:System.Windows.Forms.dll `
    /r:System.Drawing.dll `
    /out:"$OutExe" `
    "$SourceCs"

if ($LASTEXITCODE -ne 0) {
    throw "csc.exe failed with exit code $LASTEXITCODE"
}

$size = (Get-Item $OutExe).Length
Write-Host "[build_exe] Built $OutExe ($size bytes)" -ForegroundColor Green
