[CmdletBinding()]
param(
    [ValidateSet("Start", "Stop", "Restart", "Status", "Check", "Once", "TaskStart", "TaskStop", "TaskStatus", "TaskUninstall")]
    [string]$Action = "Start",
    [string]$Config
)
$target = Join-Path $PSScriptRoot "operations\tools\start-worker.ps1"
if ($Config) { & $target -Action $Action -Config $Config } else { & $target -Action $Action }
exit $LASTEXITCODE
