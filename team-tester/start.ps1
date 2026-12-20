# Run in Windows PowerShell: powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
function Invoke-Compose {
    & docker compose --env-file .env --env-file release.env @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed (exit $LASTEXITCODE). See the preceding error." }
}
function New-RandomHex {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ([BitConverter]::ToString($bytes)).Replace("-", "").ToLowerInvariant()
}
if (-not (Test-Path release.env)) { throw "Download the finished tester-kit artifact from a successful GitHub Publish LearnTrack image run." }
$osType = & docker info --format '{{.OSType}}'
if ($LASTEXITCODE -ne 0 -or $osType -ne 'linux') { throw "Start Docker Desktop (Linux containers), then retry." }
& docker compose version
if ($LASTEXITCODE -ne 0) { throw "Install or update Docker Compose v2." }
if (-not (Test-Path .env)) {
    $provider = (Read-Host "Provider [1=Gemini (default), 2=Claude]").Trim()
    if ($provider -eq "" -or $provider -eq "1") {
        $provider = "gemini"; $keyName = "GEMINI_API_KEY"
        $modelLine = "GEMINI_MODEL=gemini-3.5-flash-lite"
        $temperatures = @("ANALYZER_TEMPERATURE=0.0", "TUTOR_TEMPERATURE=0.3")
    } elseif ($provider -eq "2") {
        $provider = "anthropic"; $keyName = "ANTHROPIC_API_KEY"
        $modelLine = "ANTHROPIC_MODEL=claude-sonnet-5-5"
        $temperatures = @("ANALYZER_TEMPERATURE=", "TUTOR_TEMPERATURE=")
    } else { throw "Choose 1 or 2." }
    $secureKey = Read-Host "Enter your own API key (hidden)" -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    try { $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr).Trim() }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr); $secureKey.Dispose() }
    if ($key -notmatch '^[A-Za-z0-9_.-]+$') { throw "Empty or unexpected API key format. No config saved." }
    $lines = @(
        "POSTGRES_PASSWORD=$(New-RandomHex)"
        "NEO4J_PASSWORD=$(New-RandomHex)"
        "AUTH_SECRET=$(New-RandomHex)"
        "LT_TEAM_PORT=8081"
        "LLM_PROVIDER=$provider"
        "$keyName=$key"
        $modelLine
        "LLM_MIN_INTERVAL_SECONDS=6"
        "PILOT_ACCESS_ENABLED=false"
        "PILOT_DAILY_TURN_LIMIT=0"
        "PILOT_REQUIRE_NOTICE=false"
        "PILOT_INVITE_ONLY=false"
        "ALLOW_STUDENT_REGISTRATION=true"
    ) + $temperatures
    # Create, never replace, a saved configuration.
    $stream = [IO.File]::Open((Join-Path $PSScriptRoot ".env"), [IO.FileMode]::CreateNew)
    try {
        $data = [Text.Encoding]::ASCII.GetBytes(($lines -join "`n") + "`n")
        $stream.Write($data, 0, $data.Length)
    } finally { $stream.Dispose() }
    Remove-Variable key, lines, data -ErrorAction SilentlyContinue
    Write-Host "Private .env created. Keep this file; database passwords must not change."
}
Invoke-Compose pull
Invoke-Compose stop backend
Invoke-Compose up -d --wait --wait-timeout 480 postgres neo4j
Invoke-Compose up --no-deps --force-recreate --exit-code-from init init
Invoke-Compose up -d --no-deps --wait --wait-timeout 480 backend
Invoke-Compose ps -a
$portLine = Get-Content .env | Where-Object { $_ -match '^LT_TEAM_PORT=' } | Select-Object -Last 1
$port = if ($portLine) { ($portLine -split '=', 2)[1] } else { "8081" }
Write-Host "LearnTrack is ready: http://localhost:$port"
Start-Process "http://localhost:$port"
