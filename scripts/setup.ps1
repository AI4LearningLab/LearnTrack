$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
if (!(Test-Path .env)) {
    $content = Get-Content .env.example -Raw
    function New-Secret {
        $bytes = New-Object byte[] 32
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        return ([BitConverter]::ToString($bytes)).Replace('-','').ToLowerInvariant()
    }
    $content = $content -replace '(?m)^POSTGRES_PASSWORD=.*$', ('POSTGRES_PASSWORD=' + (New-Secret))
    $content = $content -replace '(?m)^NEO4J_PASSWORD=.*$', ('NEO4J_PASSWORD=' + (New-Secret))
    $content = $content -replace '(?m)^AUTH_SECRET=.*$', ('AUTH_SECRET=' + (New-Secret))
    [IO.File]::WriteAllText((Join-Path (Get-Location) '.env'), $content, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host 'Created .env with random local database passwords and auth secret.'
} else { Write-Host 'Existing .env preserved. Verify AUTH_SECRET and model configuration.' }
Write-Host 'Open .env, add GEMINI_API_KEY, and confirm GEMINI_MODEL is available.'
Write-Host 'Then run: docker compose up --build -d'
