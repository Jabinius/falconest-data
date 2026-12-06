[CmdletBinding()]
param([string]$Config)
$target = Join-Path $PSScriptRoot "..\..\worker\tools\migrate-output-protocol.ps1"
if ($Config) { & $target -Config $Config } else { & $target }
exit $LASTEXITCODE
