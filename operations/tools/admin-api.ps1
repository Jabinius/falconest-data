[CmdletBinding()]
param(
    [int]$Port = 8790
)

. (Join-Path $PSScriptRoot "common.ps1")
$env:FALCONEST_ADMIN_PORT = [string]$Port
& $RootPython -m operations.admin_api.app
exit $LASTEXITCODE
