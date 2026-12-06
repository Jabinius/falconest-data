[CmdletBinding()]
param(
    [string]$Action = "Start",
    [string]$Config
)
$target = Join-Path $PSScriptRoot "..\..\worker\tools\start-worker.ps1"
if ($Config) { & $target -Action $Action -Config $Config } else { & $target -Action $Action }
exit $LASTEXITCODE
