[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Framework,
    [Alias("Input")][Parameter(Mandatory = $true)][string]$InputPath,
    [string]$Version,
    [string]$Mode,
    [string]$OutputRoot,
    [ValidateSet("local", "online")]
    [string]$ExecutionProfile = "local"
)
$target = Join-Path $PSScriptRoot "operations\tools\convert.ps1"
$params = @{ Framework = $Framework; InputPath = $InputPath }
if ($Version) { $params.Version = $Version }
if ($Mode) { $params.Mode = $Mode }
if ($OutputRoot) { $params.OutputRoot = $OutputRoot }
if ($ExecutionProfile) { $params.ExecutionProfile = $ExecutionProfile }
& $target @params
exit $LASTEXITCODE
