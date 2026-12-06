[CmdletBinding(SupportsShouldProcess = $true)]
param([switch]$Apply)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Split-Path -Parent $PSScriptRoot)).Path
$allowedRoot = [System.IO.Path]::GetFullPath($projectRoot).TrimEnd('\')
$runtime = Join-Path $projectRoot "pipeline\frameworks\mineru\versions\3.4.4\runtime"
$targets = @(
    (Join-Path $runtime ".cache\uv"),
    (Join-Path $runtime "models\huggingface"),
    (Join-Path $runtime "tools\uv.zip"),
    (Join-Path $projectRoot "operations\data\tmp"),
    (Join-Path $projectRoot "benchmarks\runs\legacy-mineru-mode-comparison\tools")
)
$sourceRoots = @(
    (Join-Path $projectRoot "pipeline\data\tmp"),
    (Join-Path $projectRoot "worker\data"),
    (Join-Path $projectRoot "operations\tests"),
    (Join-Path $projectRoot ".agents\skills")
)
foreach ($sourceRoot in $sourceRoots) {
    if (Test-Path -LiteralPath $sourceRoot) {
        $targets += Get-ChildItem -LiteralPath $sourceRoot -Directory -Recurse -Filter "__pycache__" -ErrorAction SilentlyContinue |
            ForEach-Object FullName
    }
}

$manifestDir = Join-Path $projectRoot "data\archive\cleanup"
New-Item -ItemType Directory -Path $manifestDir -Force | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$manifestPath = Join-Path $manifestDir "cleanup-$stamp.json"
$items = foreach ($target in ($targets | Select-Object -Unique)) {
    $full = [System.IO.Path]::GetFullPath($target)
    if (-not $full.StartsWith($allowedRoot + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing target outside project: $full"
    }
    if (-not (Test-Path -LiteralPath $full)) { continue }
    $entry = Get-Item -LiteralPath $full
    $bytes = if ($entry.PSIsContainer) {
        (Get-ChildItem -LiteralPath $full -File -Recurse -ErrorAction SilentlyContinue |
            Measure-Object Length -Sum).Sum
    } else { $entry.Length }
    $fileHash = $null
    $treeIndexHash = $null
    if ($entry.PSIsContainer) {
        $relativeIndex = Get-ChildItem -LiteralPath $full -File -Recurse -Force -ErrorAction SilentlyContinue |
            Sort-Object FullName |
            ForEach-Object {
                $relative = $_.FullName.Substring($full.Length).TrimStart('\')
                "$relative|$($_.Length)"
        }
        $indexBytes = [System.Text.Encoding]::UTF8.GetBytes(($relativeIndex -join "`n"))
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try {
            $treeIndexHash = ([BitConverter]::ToString($sha.ComputeHash($indexBytes))).Replace("-", "").ToLowerInvariant()
        } finally {
            $sha.Dispose()
        }
    } else {
        $fileHash = (Get-FileHash -LiteralPath $full -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    [pscustomobject]@{
        path = $full
        bytes = [int64]$bytes
        kind = if ($entry.PSIsContainer) { "directory" } else { "file" }
        sha256 = $fileHash
        tree_index_sha256 = $treeIndexHash
    }
}
[pscustomobject]@{
    generated_at = (Get-Date).ToUniversalTime().ToString("o")
    applied = [bool]$Apply
    targets = @($items)
    total_bytes = [int64](($items | Measure-Object bytes -Sum).Sum)
} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $manifestPath -Encoding utf8

if ($Apply) {
    foreach ($item in $items) {
        if ($PSCmdlet.ShouldProcess($item.path, "Remove rebuildable cache")) {
            Remove-Item -LiteralPath $item.path -Recurse -Force
        }
    }
}
Write-Output $manifestPath
