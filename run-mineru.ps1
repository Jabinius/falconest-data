[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$InputDirectory,
    [Parameter(Position = 1)]
    [string]$OutputDirectory,
    [ValidateSet("vlm-engine", "pipeline-ocr", "hybrid-high")]
    [string]$Mode = "hybrid-high"
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if (-not $InputDirectory) { $InputDirectory = Join-Path $root "pipeline\data\input\local" }
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $root "pipeline\data\runs" }
if (-not (Test-Path -LiteralPath $InputDirectory -PathType Container)) {
    New-Item -ItemType Directory -Path $InputDirectory -Force | Out-Null
}
$pdfs = @(Get-ChildItem -LiteralPath $InputDirectory -Filter "*.pdf" -File)
if (-not $pdfs) {
    Write-Host "No PDF files found in $InputDirectory" -ForegroundColor Yellow
    exit 0
}
foreach ($pdf in $pdfs) {
    & (Join-Path $root "operations\tools\convert.ps1") `
        -Framework mineru `
        -Mode $Mode `
        -Input $pdf.FullName `
        -OutputRoot $OutputDirectory
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
