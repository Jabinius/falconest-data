[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Framework,
    [Parameter(Mandatory = $true)]
    [Alias("Input")]
    [string]$InputPath,
    [string]$Version,
    [string]$Mode,
    [string]$OutputRoot,
    [ValidateSet("local", "online")]
    [string]$ExecutionProfile = "local"
)

. (Join-Path $PSScriptRoot "common.ps1")
if (-not $OutputRoot) { $OutputRoot = Join-Path $ProjectRoot "pipeline\data\runs" }
$arguments = @(
    "-m", "pipeline.cli", "convert",
    "--framework", $Framework,
    "--input", (Resolve-Path -LiteralPath $InputPath).Path,
    "--output-root", $OutputRoot,
    "--execution-profile", $ExecutionProfile
)
if ($Version) { $arguments += @("--version", $Version) }
if ($Mode) { $arguments += @("--mode", $Mode) }
& $RootPython @arguments
exit $LASTEXITCODE
