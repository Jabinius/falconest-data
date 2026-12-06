[CmdletBinding()]
param([switch]$Apply)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Split-Path -Parent $PSScriptRoot)).Path
$minerLegacy = Join-Path $projectRoot "MinerU"
$minerRuntime = Join-Path $projectRoot "pipeline\frameworks\mineru\versions\3.4.4\runtime"
if (-not $Apply) {
    Write-Output "Would move $minerLegacy -> $minerRuntime and create a compatibility junction."
    exit 0
}
if ((Test-Path -LiteralPath $minerLegacy) -and -not (Test-Path -LiteralPath $minerRuntime)) {
    New-Item -ItemType Directory -Path (Split-Path -Parent $minerRuntime) -Force | Out-Null
    Move-Item -LiteralPath $minerLegacy -Destination $minerRuntime
    New-Item -ItemType Junction -Path $minerLegacy -Target $minerRuntime | Out-Null
}

$inputTarget = Join-Path $projectRoot "pipeline\data\input\local"
New-Item -ItemType Directory -Path $inputTarget -Force | Out-Null
if (Test-Path -LiteralPath (Join-Path $projectRoot "PDF")) {
    Get-ChildItem -LiteralPath (Join-Path $projectRoot "PDF") -File |
        ForEach-Object {
            $destination = Join-Path $inputTarget $_.Name
            if (-not (Test-Path -LiteralPath $destination)) {
                Move-Item -LiteralPath $_.FullName -Destination $destination
            }
        }
}

$legacyArchive = Join-Path $projectRoot "operations\data\archive\legacy"
New-Item -ItemType Directory -Path $legacyArchive -Force | Out-Null
$legacyOutput = Join-Path $minerRuntime "output"
if (Test-Path -LiteralPath $legacyOutput) {
    $target = Join-Path $legacyArchive "mineru-output"
    if (-not (Test-Path -LiteralPath $target)) {
        Move-Item -LiteralPath $legacyOutput -Destination $target
        New-Item -ItemType Junction -Path $legacyOutput -Target $target | Out-Null
    }
}
