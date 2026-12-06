[CmdletBinding()]
param(
    [string]$Config
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

if (-not $Config) {
    $Config = Join-Path $ProjectRoot "worker\config\worker.local.yaml"
}
& $RootPython -m worker.migrate `
    --config ([System.IO.Path]::GetFullPath($Config)) `
    --migration (Join-Path $ProjectRoot "worker\migrations\004_output_protocol_3_0_1.sql")
exit $LASTEXITCODE
