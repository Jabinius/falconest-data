[CmdletBinding()]
param(
    [string]$Framework,
    [string]$Version,
    [ValidateSet("local", "online")]
    [string]$ExecutionProfile = "local"
)
$target = Join-Path $PSScriptRoot "operations\tools\doctor.ps1"
$params = @{}
if ($Framework) { $params.Framework = $Framework }
if ($Version) { $params.Version = $Version }
if ($ExecutionProfile) { $params.ExecutionProfile = $ExecutionProfile }
& $target @params
exit $LASTEXITCODE
