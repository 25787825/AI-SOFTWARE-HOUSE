<#
.SYNOPSIS
    Runs a local media + cloud DB backup and verifies archive integrity via SHA-256 recovery test.
#>
param(
    [string]$PythonPath = "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
    [string]$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
    [string]$LocalMediaRoot = "C:\desi hood cars"
)

$ErrorActionPreference = "Stop"
$RunnerScript = Join-Path $RepoRoot "windows_sync_agent\run_agent.py"

Push-Location $RepoRoot
try {
    & $PythonPath $RunnerScript --root $LocalMediaRoot --backup-now
    if ($LASTEXITCODE -ne 0) {
        throw "Backup and recovery verification failed with exit code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}
