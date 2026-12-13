<#
.SYNOPSIS
    Registers a Windows Task Scheduler job to run the Hybrid Media Sync Agent in the background on startup/logon.
#>
param(
    [string]$TaskName = "AISoftwareHouse-MediaSyncAgent",
    [string]$PythonPath = "$env:LOCALAPPDATA\Programs\Python\Python311\pythonw.exe",
    [string]$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
    [string]$LocalMediaRoot = "C:\desi hood cars",
    [int]$PollIntervalSeconds = 30
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $PythonPath)) {
    $fallback = "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"
    if (Test-Path $fallback) {
        $PythonPath = $fallback
    } else {
        throw "Python executable not found at '$PythonPath'. Install Python 3.11+ or pass -PythonPath."
    }
}

$RunnerScript = Join-Path $RepoRoot "windows_sync_agent\run_agent.py"
if (-not (Test-Path $RunnerScript)) {
    throw "Sync agent runner not found at '$RunnerScript'."
}

$Arguments = "`"$RunnerScript`" --interval $PollIntervalSeconds --root `"$LocalMediaRoot`""

$Action = New-ScheduledTaskAction -Execute $PythonPath -Argument $Arguments -WorkingDirectory $RepoRoot
$TriggerLogon = New-ScheduledTaskTrigger -AtLogOn
$TriggerStartup = New-ScheduledTaskTrigger -AtStartup
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Days 0) `
    -Hidden

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger @($TriggerLogon, $TriggerStartup) `
    -Settings $Settings `
    -Description "AI Software House outbound-HTTPS Windows Local Media Synchronization Agent" `
    -Force

Write-Output "Scheduled task '$TaskName' registered successfully."
Write-Output "Command: $PythonPath $Arguments"
