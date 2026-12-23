$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
if (!(Test-Path .env)) { throw 'Run setup.ps1 and configure .env first.' }
function Invoke-DockerChecked { param([Parameter(ValueFromRemainingArguments=$true)][string[]]$Args) & docker @Args; if ($LASTEXITCODE -ne 0) { throw "Docker command failed ($LASTEXITCODE)." } }
# Refuse to overwrite any database. Start only the database service first.
Invoke-DockerChecked compose up -d --wait postgres
$count = & docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT count(*) FROM pg_tables WHERE schemaname = current_schema();"'
if ($LASTEXITCODE -ne 0) { throw 'Database inspection failed.' }
if (($count | Out-String).Trim() -ne '0') { throw 'Target database is not empty. Restore refused. Use a separate fresh Compose project/volume; do not delete existing research.' }
$backup = 'db_exports/stage6_heldout_planned_54119b68.pgdump'
if (!(Test-Path $backup)) { throw 'Research backup missing.' }
Invoke-DockerChecked compose cp $backup postgres:/tmp/learntrack-research.pgdump
Invoke-DockerChecked compose exec -T postgres sh -c 'pg_restore --single-transaction --exit-on-error --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB" /tmp/learntrack-research.pgdump'
Write-Host 'Research backup restored. Now run docker compose up --build -d (initialization upgrades the schema).'
