[CmdletBinding()]
param(
    [string]$Config,
    [switch]$Once
)

. (Join-Path $PSScriptRoot "common.ps1")
if (-not $Config) { $Config = Join-Path $ProjectRoot "worker\config\worker.yaml" }
$arguments = @("-m", "worker.cli", "--config", $Config)
if ($Once) { $arguments += "--once" }
& $RootPython @arguments
exit $LASTEXITCODE
