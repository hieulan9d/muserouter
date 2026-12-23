param(
    [string] $Python = '.venv/Scripts/python.exe',
    [switch] $RouterOnly
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$results = [ordered]@{}
$oldPath = $env:PATH

function Invoke-Check($Name, [scriptblock] $Check) {
    Write-Host "`n=== $Name ==="
    try {
        $global:LASTEXITCODE = 0
        & $Check
        $results[$Name] = $LASTEXITCODE
    } catch {
        Write-Warning $_.Exception.Message
        $results[$Name] = 1
    }
}

Push-Location $root
try {
    # Git for Windows may ship OpenSSL outside PATH. Use the installed binary
    # only in this subprocess so the offline TLS fixture can run too.
    if (-not (Get-Command openssl -ErrorAction SilentlyContinue)) {
        foreach ($git in @(Get-Command git -CommandType Application -ErrorAction Stop)) {
            $opensslBin = Join-Path (Split-Path -Parent (Split-Path -Parent $git.Source)) 'usr/bin'
            if (Test-Path -LiteralPath (Join-Path $opensslBin 'openssl.exe') -PathType Leaf) {
                $env:PATH += [IO.Path]::PathSeparator + $opensslBin
                break
            }
        }
    }
    Invoke-Check 'Git diff check' { git diff --check }
    Invoke-Check 'Customer OpenAPI export' { & $Python scripts/export_muse_v2_openapi.py --check }
    Invoke-Check 'Router pytest' { & $Python -m pytest tests -q -rs }
    Invoke-Check 'Router Dashboard' { node tests/test_dashboard_health.cjs }
    Invoke-Check 'Router Dashboard V2' { node tests/test_dashboard_v2.cjs }
    Invoke-Check 'Standalone Python and Node clients' {
        $priorPythonPath = $env:PYTHONPATH
        try {
            $env:PYTHONPATH = Join-Path $root 'src'
            & $Python tests/muse_v2_clients_integration.py
        } finally { $env:PYTHONPATH = $priorPythonPath }
    }

    if (-not $RouterOnly) {
        Set-Location 'studio/infinite_canvas'
        Invoke-Check 'Studio server typecheck' { pnpm --filter @infinite-canvas/server exec tsc --noEmit }
        Invoke-Check 'Studio Workbench typecheck' { pnpm --filter @infinite-canvas/workbench exec tsc --noEmit }
        Invoke-Check 'Studio server tests' {
            $files = @(Get-ChildItem -File 'packages/server/src/server/swarm-*.test.ts' | ForEach-Object { Resolve-Path -Relative $_.FullName })
            $files += '.\packages\server\src\models\native-muse-image.test.ts'
            $files += @(Get-ChildItem -File 'packages/server/src/models/*muse-v2*.test.ts' | ForEach-Object { Resolve-Path -Relative $_.FullName })
            node --import tsx --test --test-reporter=tap @files
        }

        # tsx uses the Workbench tsconfig here; running from the workspace root
        # instead leaves its @workbench path aliases unresolved.
        Set-Location 'packages/workbench'
        Invoke-Check 'Studio Workbench tests' {
            $files = @(Get-ChildItem -File 'tests/*.test.ts' | ForEach-Object { Resolve-Path -Relative $_.FullName })
            if (-not $files.Count) { throw 'Workbench tests not found.' }
            node --import tsx --test --test-reporter=tap @files
        }
    }
} finally {
    $env:PATH = $oldPath
    Pop-Location
}

Write-Host "`n=== Exit codes ==="
$results.GetEnumerator() | Format-Table -AutoSize
if (@($results.Values | Where-Object { $_ -ne 0 }).Count) { exit 1 }
exit 0
