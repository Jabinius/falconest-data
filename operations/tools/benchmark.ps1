[CmdletBinding()]
param(
    [string[]]$Cases = @(
        "mixed-content-born-digital",
        "mixed-content-scanned",
        "mixed-content-degraded"
    ),
    [string[]]$Frameworks = @("mineru", "docling", "paddleocr-vl"),
    [string[]]$Mode = @(),
    [string[]]$Profile = @(),
    [string]$OutputRoot,
    [switch]$Execute
)

. (Join-Path $PSScriptRoot "common.ps1")
$arguments = @(
    (Join-Path $ProjectRoot "benchmarks\tools\run_matrix.py"),
    "--project-root",
    $ProjectRoot,
    "--cases"
)
$arguments += $Cases
$arguments += "--frameworks"
$arguments += $Frameworks
foreach ($item in $Mode) {
    $arguments += @("--mode", $item)
}
foreach ($item in $Profile) {
    $arguments += @("--profile", $item)
}
if ($OutputRoot) {
    $arguments += @("--output-root", $OutputRoot)
}
if ($Execute) {
    $arguments += "--execute"
}
& $RootPython @arguments
exit $LASTEXITCODE
