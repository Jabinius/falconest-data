[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string[]]$Runs,
    [string]$ReportDirectory,
    [string]$Gold
)

. (Join-Path $PSScriptRoot "common.ps1")
if (-not $ReportDirectory) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $ReportDirectory = Join-Path $ProjectRoot "benchmarks\reports\$stamp"
}
$arguments = @("-m", "pipeline.validation.compare", "--report-dir", $ReportDirectory)
if ($Gold) {
    $arguments += @("--gold", $Gold)
}
$arguments += $Runs
& $RootPython @arguments
exit $LASTEXITCODE
