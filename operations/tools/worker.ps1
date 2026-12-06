[CmdletBinding()]
param([string]$Config, [switch]$Once)
$target = Join-Path $PSScriptRoot "..\..\worker\tools\worker.ps1"
$params = @{}
if ($Config) { $params.Config = $Config }
if ($Once) { $params.Once = $true }
& $target @params
exit $LASTEXITCODE
