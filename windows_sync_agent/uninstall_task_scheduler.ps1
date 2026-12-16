<#
.SYNOPSIS
    Unregisters the Windows Task Scheduler job for the Hybrid Media Sync Agent.
#>
param(
    [string]$TaskName = "AISoftwareHouse-MediaSyncAgent"
)

$ErrorActionPreference = "Stop"

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Scheduled task '$TaskName' removed."
} else {
    Write-Output "Scheduled task '$TaskName' is not currently registered."
}
