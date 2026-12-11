[CmdletBinding()]
param(
    [string]$ArchiveRoot = $env:FALCONEST_ARCHIVE_ROOT,
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot)
)
$ErrorActionPreference = 'Stop'
if (-not $ArchiveRoot) { throw 'Pass -ArchiveRoot or set FALCONEST_ARCHIVE_ROOT to the H-drive archive root.' }
$ArchiveRoot = (Resolve-Path -LiteralPath $ArchiveRoot).Path
$ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot)
$manifestPath = Join-Path $ArchiveRoot 'ARCHIVE-MANIFEST.json'
$payloadRoot = Join-Path $ArchiveRoot 'payload'
if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) { throw "Archive manifest not found: $manifestPath" }
if (-not (Test-Path -LiteralPath $payloadRoot -PathType Container)) { throw "Archive payload not found: $payloadRoot" }
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$payloadPrefix = [IO.Path]::GetFullPath($payloadRoot).TrimEnd('\') + '\'
$restored = 0
foreach ($entry in $manifest.entries) {
    $relative = [string]$entry.path
    $source = [IO.Path]::GetFullPath((Join-Path $payloadRoot $relative))
    if (-not $source.StartsWith($payloadPrefix, [StringComparison]::OrdinalIgnoreCase)) { throw "Unsafe archive path: $relative" }
    if (-not (Test-Path -LiteralPath $source -PathType Container)) { throw "Archived directory missing: $relative" }
    $destination = Join-Path $ProjectRoot $relative
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    & robocopy $source $destination /E /COPY:DAT /DCOPY:DAT /XJ /R:2 /W:1
    if ($LASTEXITCODE -ge 8) { throw "Robocopy failed for $relative with exit code $LASTEXITCODE" }
    $restored++
}
Write-Output "Restored $restored archived directories. Dependencies can be rebuilt with recovery/restore.ps1."