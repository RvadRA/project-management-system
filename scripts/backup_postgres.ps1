param(
    [string]$ComposeFile = "docker-compose.yml",
    [string]$DestinationDirectory = "backups/postgres"
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$composePath = Join-Path $repoRoot $ComposeFile
if (-not (Test-Path -LiteralPath $composePath -PathType Leaf)) {
    throw "Compose file not found: $composePath"
}

$destination = Join-Path $repoRoot $DestinationDirectory
New-Item -ItemType Directory -Force -Path $destination | Out-Null
$stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss_UTC")
$fileName = "projectms_$stamp.dump"
$containerPath = "/tmp/$fileName"
$backupPath = Join-Path $destination $fileName

Push-Location $repoRoot
try {
    & docker compose -f $composePath exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f "$1"' sh $containerPath
    if ($LASTEXITCODE -ne 0) { throw "pg_dump failed with exit code $LASTEXITCODE" }

    & docker compose -f $composePath cp "db:$containerPath" $backupPath
    if ($LASTEXITCODE -ne 0) { throw "Could not copy dump from the database container" }

    & docker compose -f $composePath exec -T db rm -f $containerPath
    if ($LASTEXITCODE -ne 0) { throw "Backup copied, but temporary container file cleanup failed: $containerPath" }
    Write-Output "PostgreSQL backup created: $backupPath"
}
finally {
    Pop-Location
}
