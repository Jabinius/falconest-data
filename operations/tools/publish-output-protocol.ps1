[CmdletBinding()]
param([string]$Config, [switch]$UpdateLatest)
$target = Join-Path $PSScriptRoot "..\..\worker\tools\publish-output-protocol.ps1"
$params = @{}
if ($Config) { $params.Config = $Config }
if ($UpdateLatest) { $params.UpdateLatest = $true }
& $target @params
exit $LASTEXITCODE
