[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('infinity-parser2-flash','florence-2')]
    [string]$Component,
    [string]$UvExe
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$basePython = Join-Path $projectRoot 'pipeline/frameworks/mineru/versions/3.4.4/runtime/.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $basePython)) { throw 'Restore mineru-3.4.4 first with recovery/restore.ps1.' }
if (-not $UvExe) { $UvExe = Join-Path $projectRoot '.recovery-tools/uv.exe' }
if (-not (Test-Path -LiteralPath $UvExe)) { throw 'Restore the base Python component first so pinned uv is available.' }
if ($Component -eq 'infinity-parser2-flash') {
    $overlay = Join-Path $projectRoot 'pipeline/frameworks/infinity-parser2-flash/overlay'
    $lock = Join-Path $PSScriptRoot 'locks/infinity-overlay.txt'
} else {
    $overlay = Join-Path $projectRoot 'pipeline/frameworks/florence-2/versions/7c0fd5647b7d9dc0670820f053197167946cc26f/site-packages'
    $lock = Join-Path $PSScriptRoot 'locks/florence-2.txt'
}
if ((Test-Path -LiteralPath $overlay) -and (Get-ChildItem -LiteralPath $overlay -Force | Select-Object -First 1)) {
    throw "Refusing to overwrite an existing overlay: $overlay"
}
New-Item -ItemType Directory -Path $overlay -Force | Out-Null
& $UvExe pip install --python $basePython --target $overlay --no-deps --requirements $lock
if ($LASTEXITCODE -ne 0) { throw "Overlay restore failed for $Component" }
Write-Output "Restored $Component overlay. Restore models from the H archive before inference."