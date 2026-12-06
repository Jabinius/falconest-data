[CmdletBinding()]
param(
    [string]$Framework,
    [string]$Version,
    [ValidateSet("local", "online")]
    [string]$ExecutionProfile = "local"
)

. (Join-Path $PSScriptRoot "common.ps1")
$arguments = @("-m", "pipeline.cli", "doctor")
if ($Framework) { $arguments += @("--framework", $Framework) }
if ($Version) { $arguments += @("--version", $Version) }
$arguments += @("--execution-profile", $ExecutionProfile)
& $RootPython @arguments
exit $LASTEXITCODE
