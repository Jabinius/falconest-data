[CmdletBinding()]
param(
    [switch]$DownloadDoclingModels,
    [switch]$PullPaddleImage
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$uv = Join-Path $projectRoot "pipeline\frameworks\mineru\versions\3.4.4\runtime\tools\uv.exe"
if (-not (Test-Path -LiteralPath $uv)) {
    $uv = Join-Path $projectRoot "pipeline\frameworks\mineru\versions\3.4.4\runtime\tools\uv.exe"
}
if (-not (Test-Path -LiteralPath $uv)) { throw "uv.exe not found" }
$python = Join-Path $projectRoot "pipeline\frameworks\mineru\versions\3.4.4\runtime\runtime\python\cpython-3.12.13-windows-x86_64-none\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    $python = Join-Path $projectRoot "pipeline\frameworks\mineru\versions\3.4.4\runtime\runtime\python\cpython-3.12.13-windows-x86_64-none\python.exe"
}

if (-not (Test-Path -LiteralPath (Join-Path $projectRoot ".venv\Scripts\python.exe"))) {
    & $uv venv (Join-Path $projectRoot ".venv") --python $python
}
& $uv pip install --python (Join-Path $projectRoot ".venv\Scripts\python.exe") -e "$projectRoot[dev]"

$doclingRoot = Join-Path $projectRoot "pipeline\frameworks\docling\versions\2.114.0"
$doclingPython = Join-Path $doclingRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $doclingPython)) {
    & $uv venv (Join-Path $doclingRoot ".venv") --python $python
}
& $uv pip install --python $doclingPython "docling==2.114.0"

if ($DownloadDoclingModels) {
    $models = Join-Path $projectRoot "pipeline\models\docling\2.114.0"
    & (Join-Path $doclingRoot ".venv\Scripts\docling-tools.exe") models download `
        layout tableformer code_formula rapidocr -o $models
}

if ($PullPaddleImage) {
    docker pull "ccr-2vdh3abv-pub.cnc.bj.baidubce.com/paddlepaddle/paddleocr-vl:paddleocr3.4-nvidia-gpu-offline"
}
