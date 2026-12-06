[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("mineru", "docling", "paddleocr-vl")]
    [string]$Framework,
    [Parameter(Mandatory = $true)]
    [string]$Version
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Split-Path -Parent $PSScriptRoot)).Path
$versionRoot = Join-Path $projectRoot "pipeline\frameworks\$Framework\versions\$Version"
$manifestPath = Join-Path $versionRoot "manifest.json"
if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
    throw "Manifest not found: $manifestPath"
}
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding utf8 | ConvertFrom-Json
$modelRecords = @()
foreach ($model in $manifest.models) {
    if ($model.path -match '^/') {
        $modelRecords += [pscustomobject]@{
            name = $model.name
            revision = $model.revision
            storage = "container"
            path = $model.path
            container_image_digest = $manifest.runtime.image_digest
            files = @()
        }
        continue
    }
    $modelRoot = [System.IO.Path]::GetFullPath((Join-Path $projectRoot $model.path))
    if (-not $modelRoot.StartsWith($projectRoot + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Model path is outside the project: $modelRoot"
    }
    if (-not (Test-Path -LiteralPath $modelRoot -PathType Container)) {
        throw "Model directory not found: $modelRoot"
    }
    $files = @(
        Get-ChildItem -LiteralPath $modelRoot -File -Recurse -Force |
            Sort-Object FullName |
            ForEach-Object {
                [pscustomobject]@{
                    path = $_.FullName.Substring($modelRoot.Length).TrimStart('\').Replace('\', '/')
                    bytes = [int64]$_.Length
                    sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
                }
            }
    )
    $modelRecords += [pscustomobject]@{
        name = $model.name
        revision = $model.revision
        storage = "local"
        path = $model.path
        files = $files
    }
}
$output = Join-Path $versionRoot "model-integrity.json"
[pscustomobject]@{
    schema_version = "1.0"
    generated_at = (Get-Date).ToUniversalTime().ToString("o")
    framework = $Framework
    version = $Version
    models = $modelRecords
} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $output -Encoding utf8

[pscustomobject]@{
    path = $output
    sha256 = (Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash.ToLowerInvariant()
    model_count = $modelRecords.Count
    file_count = [int](($modelRecords | ForEach-Object { $_.files.Count } | Measure-Object -Sum).Sum)
} | ConvertTo-Json -Depth 3
