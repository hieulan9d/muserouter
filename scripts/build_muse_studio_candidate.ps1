# Build a CLI/UI candidate without writing to apps/cli/dist or user projects.
$ErrorActionPreference = 'Stop'
$cli = Join-Path (Split-Path -Parent $PSScriptRoot) 'studio/infinite_canvas/apps/cli'
if (-not (Test-Path -LiteralPath (Join-Path $cli 'node_modules') -PathType Container)) {
    throw 'Install Studio dependencies before staging a candidate.'
}

$stage = Join-Path $cli ('node_modules/.cache/dot-muse-studio-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $stage
$ui = Join-Path $stage 'dist/ui'
$envName = 'MUSE_STUDIO_CANDIDATE_OUT'
$oldStage = [Environment]::GetEnvironmentVariable($envName, 'Process')
[Environment]::SetEnvironmentVariable($envName, $stage, 'Process')

Push-Location $cli
try {
    pnpm exec vite build --config ui/vite.config.ts --outDir $ui
    if ($LASTEXITCODE) { throw 'Candidate Workbench build failed.' }

    @'
import { build } from "esbuild";
import { readFile, copyFile } from "node:fs/promises";
import { join } from "node:path";
const target = process.env.MUSE_STUDIO_CANDIDATE_OUT;
const manifest = JSON.parse(await readFile("package.json", "utf8"));
await build({
    entryPoints: ["src/index.ts"], outfile: join(target, "dist", "index.js"), bundle: true,
    platform: "node", target: "node22", format: "esm", external: Object.keys(manifest.dependencies),
});
await copyFile("../../packages/server/agent-instructions.md", join(target, "agent-instructions.md"));
await copyFile("package.json", join(target, "package.json"));
'@ | node --input-type=module
    if ($LASTEXITCODE) { throw 'Candidate Studio CLI build failed.' }

    $entry = Join-Path $stage 'dist/index.js'
    node $entry --help
    if ($LASTEXITCODE) { throw 'Candidate CLI smoke check failed.' }
    node (Join-Path $PSScriptRoot 'smoke_muse_studio_candidate.mjs') $stage
    if ($LASTEXITCODE) { throw 'Candidate Studio localhost smoke check failed.' }
    Get-FileHash -LiteralPath $entry, (Join-Path $ui 'index.html') -Algorithm SHA256
    Write-Output "Candidate=$stage"
} finally {
    Pop-Location
    [Environment]::SetEnvironmentVariable($envName, $oldStage, 'Process')
}
