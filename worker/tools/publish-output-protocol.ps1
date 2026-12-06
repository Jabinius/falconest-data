[CmdletBinding()]
param(
    [string]$Config,
    [switch]$UpdateLatest
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

if (-not $Config) {
    $Config = Join-Path $ProjectRoot "worker\config\worker.local.yaml"
}
$arguments = @(
    "-m",
    "worker.protocol_release",
    "--config",
    [System.IO.Path]::GetFullPath($Config)
)
if ($UpdateLatest) {
    $arguments += "--update-latest"
}
& $RootPython @arguments
exit $LASTEXITCODE
