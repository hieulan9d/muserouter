# Requires PowerShell 7+ and curl.exe. Default is GET /models; never auto-retry.
[CmdletBinding(DefaultParameterSetName='List')]
param(
    [Parameter(Mandatory,ParameterSetName='Check')][string] $Preflight,
    [Parameter(Mandatory,ParameterSetName='Submit')][string] $Submit,
    [Parameter(Mandatory,ParameterSetName='Edit')][string] $EditImage,
    [Parameter(Mandatory,ParameterSetName='Edit')][string] $EditPrompt,
    [Parameter(Mandatory,ParameterSetName='Upload')][string] $Upload,
    [Parameter(Mandatory,ParameterSetName='Upload')][ValidateSet('image','audio','video')][string] $Kind,
    [Parameter(Mandatory,ParameterSetName='Recovery')][switch] $Resume,
    [string] $Journal = '.muse-curl-operation.json',
    [switch] $AllowMock
)
$ErrorActionPreference = 'Stop'
$baseText = $env:MUSE_ROUTER_BASE_URL
if (!$baseText) { $baseText = 'http://127.0.0.1:18610/v1' }
$u = [Uri]::new($baseText)
if (($u.Scheme -ne 'https' -and !($u.Scheme -eq 'http' -and $u.Host -in '127.0.0.1','localhost','[::1]')) -or
    $u.UserInfo -or $baseText -match '[\s\\?#]' -or $u.AbsolutePath -notmatch '^(?:/[A-Za-z0-9_~-]+)*/v1$') {
    throw 'Use HTTPS ending /v1, or HTTP on loopback only.'
}
$base = $u.AbsoluteUri
$key = $env:MUSE_ROUTER_API_KEY
if (!$key -or $key -notmatch '^[\x21-\x7e]{1,256}$' -or $key -match '["\\]') {
    throw 'Set MUSE_ROUTER_API_KEY. This cURL example rejects quotes/backslashes.'
}
function Call-Router([string]$Path,[string[]]$Options=@(),[string]$OperationKey) {
    # Do not expand key into curl process arguments or log raw upstream errors.
    # -q disables user .curlrc; no -L and --proto disallows non-HTTP(S).
    $config = 'header = "Authorization: Bearer ' + $key + '"'
    if ($OperationKey) { $config += [Environment]::NewLine + 'header = "Idempotency-Key: ' + $OperationKey + '"' }
    $raw = $config | curl.exe -q --config - --proto '=https,http' --noproxy '*' --max-time 60 --silent --fail "$base$Path" @Options
    if ($LASTEXITCODE -ne 0) { throw 'Router request failed or no response. If a journal exists, use -Resume.' }
    return ($raw | ConvertFrom-Json)
}
function Scope {
    $hmac = [Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes($key))
    try { [Convert]::ToHexString($hmac.ComputeHash([Text.Encoding]::UTF8.GetBytes($base))).ToLowerInvariant() }
    finally { $hmac.Dispose() }
}
function Save-Journal([string]$Model, [string]$Verification, [hashtable]$Video) {
    $id = 'muse-' + [Guid]::NewGuid().ToString('N')
    $f = [IO.File]::Open([IO.Path]::GetFullPath($Journal), 'CreateNew','Write','None')
    try {
        $record = @{model=$Model;key=$id;scope=(Scope);verification=$Verification}
        if ($Video) { foreach ($name in $Video.Keys) { $record[$name] = $Video[$name] } }
        $json = $record | ConvertTo-Json -Compress
        $f.Write([Text.Encoding]::UTF8.GetBytes($json))
        $f.Flush($true)
    } finally { $f.Dispose() }
    return $id
}
function Media-Route([string]$Model) {
    switch -CaseSensitive ($Model) {
        'muse-image-2.0' { '/images/generations' }
        'muse-video-2.0' { '/videos' }
        default { throw 'Use one explicit V2 model.' }
    }
}
function Show-Task($Task) { $Task | Select-Object id,status,verification,requested_model,actual_model,requested_duration,duration_source,actual_duration,error,output_check }
function Check($Pre) {
    if (!$Pre.available -or $Pre.verification -notin 'verified','mock' -or (!$AllowMock -and $Pre.verification -ne 'verified')) {
        throw 'Preflight did not authorize this request.'
    }
}
function Video-Duration($InputBody, $Pre) {
    $explicit = @($InputBody.duration, $InputBody.seconds) | Where-Object { $null -ne $_ }
    $explicit = @($explicit)
    foreach ($n in $explicit) {
        if (($n -isnot [int] -and $n -isnot [long]) -or $n -lt 4 -or $n -gt 30) { throw 'Pass an integral V2 duration.' }
    }
    if ($explicit.Count -eq 2 -and $explicit[0] -ne $explicit[1]) { throw 'Conflicting duration/seconds.' }
    $source = $Pre.duration_source
    if ($null -eq $source) {
        if (!$explicit.Count -or $Pre.duration -ne $explicit[0]) {
            throw 'This Router cannot confirm prompt/automatic duration. No generation sent.'
        }
        return @{duration=$explicit[0]}
    }
    $want = $Pre.requested_duration
    $hasDuration = $null -ne $Pre.PSObject.Properties['requested_duration'] -and $null -ne $Pre.PSObject.Properties['duration']
    if (!$hasDuration -or $Pre.duration -ne $want -or $source -cnotin 'prompt','api','both','auto' -or
        ($source -ceq 'auto' -and $null -ne $want) -or
        ($source -cne 'auto' -and (($want -isnot [int] -and $want -isnot [long]) -or $want -lt 4 -or $want -gt 30)) -or
        ($explicit.Count -and ($want -ne $explicit[0] -or $source -cnotin 'api','both')) -or
        (!$explicit.Count -and $source -cnotin 'prompt','auto')) {
        throw 'Router duration proof does not match this request. No generation sent.'
    }
    return @{duration=$want;duration_source=$source}
}
function Safe-Path([string]$LocalPath) {
    $p = (Get-Item -LiteralPath $LocalPath -ErrorAction Stop).FullName
    if ($p -match '[";,]') { throw 'For this cURL demo, choose a path without quote, comma or semicolon.' }
    return $p
}
switch ($PSCmdlet.ParameterSetName) {
    'List' { Call-Router '/models' }
    'Check' { Call-Router '/media/preflight' @('-H','Content-Type: application/json','--data-binary',('@'+(Safe-Path $Preflight))) }
    'Upload' {
        Call-Router '/files' @('--form-string',("kind=$Kind"),'--form',('file=@'+(Safe-Path $Upload)))
    }
    'Recovery' {
        $r = Get-Content -LiteralPath $Journal -Raw | ConvertFrom-Json
        if ($r.scope -ne (Scope) -or $r.key -notmatch '^muse-[a-f0-9]{32}$') { throw 'Invalid journal or changed Base URL/API key.' }
        Show-Task (Call-Router ((Media-Route $r.model) + '/by-key/current') @() $r.key)
    }
    'Submit' {
        $file = Safe-Path $Submit
        if ((Get-Item -LiteralPath $file).Length -gt 140MB) { throw 'Oversized request.' }
        $payload = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
        $path = Media-Route $payload.model
        if ($payload.describe_only -or ($path -eq '/images/generations' -and ($payload.async -ne $true -or $payload.response_format -eq 'b64_json'))) {
            throw 'Use an exact request, async:true for image and a URL result.'
        }
        $args = @('-H','Content-Type: application/json','--data-binary',('@'+$file))
        $p = Call-Router '/media/preflight' $args
        Check $p
        if ($p.model -cne $payload.model) { throw 'Preflight result conflicts with the requested model.' }
        $video = if ($path -eq '/videos') { Video-Duration $payload $p } else { $null }
        $id = Save-Journal $payload.model $p.verification $video
        Show-Task (Call-Router $path $args $id)
    }
    'Edit' {
        # Snapshot private in memory for preflight and multipart to match exactly.
        $file = Safe-Path $EditImage
        if ((Get-Item -LiteralPath $file).Length -gt 20MB) { throw 'Oversized image.' }
        $mime = @{'.png'='image/png';'.jpg'='image/jpeg';'.jpeg'='image/jpeg';'.webp'='image/webp'}[[IO.Path]::GetExtension($file).ToLowerInvariant()]
        if (!$mime) { throw 'Use PNG, JPEG or WebP.' }
        # Use disposable files (original untouched) to avoid file changes between checks.
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ('muse-edit-'+[Guid]::NewGuid())
        New-Item -ItemType Directory -Path $tmp | Out-Null
        $snapshot = Join-Path $tmp ('reference'+[IO.Path]::GetExtension($file))
        $manifest = Join-Path $tmp 'preflight.json'
        try {
            Copy-Item -LiteralPath $file -Destination $snapshot
            $bytes = [IO.File]::ReadAllBytes($snapshot)
            if ($bytes.Length -gt 20MB) { throw 'Oversized image.' }
            $pData = @{model='muse-image-2.0';prompt=$EditPrompt;size='1:1';async=$true;reference_images=@(
                @{source=('data:'+$mime+';base64,'+[Convert]::ToBase64String($bytes));role='reference';order=0}
            )} | ConvertTo-Json -Depth 7 -Compress
            [IO.File]::WriteAllText($manifest,$pData)
            $p = Call-Router '/media/preflight' @('-H','Content-Type: application/json','--data-binary',('@'+$manifest))
            Check $p
            $id = Save-Journal 'muse-image-2.0' $p.verification
            Show-Task (Call-Router '/images/edits' @(
                '--form-string','model=muse-image-2.0','--form-string',"prompt=$EditPrompt",
                '--form-string','size=1:1','--form-string','async=true','--form',"image=@$snapshot;type=$mime"
            ) $id)
        } finally {
            if (Test-Path -LiteralPath $manifest) { Remove-Item -LiteralPath $manifest }
            if (Test-Path -LiteralPath $snapshot) { Remove-Item -LiteralPath $snapshot }
            Remove-Item -LiteralPath $tmp
        }
    }
}
