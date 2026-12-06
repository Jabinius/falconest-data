[CmdletBinding()]
param([switch]$Force)
$target = Join-Path $PSScriptRoot "operations\tools\install-local.ps1"
if ($Force) { & $target -Force } else { & $target }
exit $LASTEXITCODE
