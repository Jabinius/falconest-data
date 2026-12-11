[CmdletBinding()]
param(
    [ValidateSet('core','docling-2.114.0','docling-2.115.0','mineru-3.4.4','olmocr-evaluator','opendataloader')]
    [string]$Component = 'core',
    [string]$UvExe,
    [string]$PythonExe,
    [string]$JavaHome,
    [switch]$Resume
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
& (Join-Path $PSScriptRoot 'initialize-layout.ps1')
$toolsRoot = Join-Path $projectRoot '.recovery-tools'
if (-not $UvExe) {
    $UvExe = Join-Path $toolsRoot 'uv.exe'
    if (-not (Test-Path -LiteralPath $UvExe)) {
        New-Item -ItemType Directory -Path $toolsRoot -Force | Out-Null
        $archive = Join-Path $toolsRoot 'uv-0.11.31.zip'
        Invoke-WebRequest -Uri 'https://github.com/astral-sh/uv/releases/download/0.11.31/uv-x86_64-pc-windows-msvc.zip' -OutFile $archive
        Expand-Archive -LiteralPath $archive -DestinationPath $toolsRoot -Force
    }
}
$actualVersion = & $UvExe --version
if ($LASTEXITCODE -ne 0 -or $actualVersion -notmatch '^uv 0\.11\.31(?:\s|$)') { throw 'uv 0.11.31 is required' }
$env:UV_PYTHON_INSTALL_DIR = Join-Path $toolsRoot 'python'
$env:UV_CACHE_DIR = Join-Path $toolsRoot 'cache'
if (-not $PythonExe) {
    & $UvExe python install 3.12.13
    if ($LASTEXITCODE -ne 0) { throw 'Python download failed' }
    $PythonExe = & $UvExe python find --managed-python 3.12.13
    if ($LASTEXITCODE -ne 0) { throw 'Managed Python not found' }
}
$version = & $PythonExe -I -B --version
if ($LASTEXITCODE -ne 0 -or $version -ne 'Python 3.12.13') { throw 'Python 3.12.13 is required' }
$map = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'environment-map.json') -Raw | ConvertFrom-Json
$envRoot = Join-Path $projectRoot $map.$Component
$opendataloaderWheel = $null
if ($Component -eq 'opendataloader') {
    $artifacts = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'required-artifacts.json') -Raw | ConvertFrom-Json
    $artifact = $artifacts.opendataloader
    $javaArtifact = $artifacts.java
    $downloadRoot = Join-Path $toolsRoot 'downloads'
    New-Item -ItemType Directory -Path $downloadRoot -Force | Out-Null

    $release = Invoke-RestMethod -Uri $artifact.pypi_json -TimeoutSec 120
    $wheelInfo = $release.urls | Where-Object { $_.filename -eq $artifact.filename } | Select-Object -First 1
    if (-not $wheelInfo -or $wheelInfo.digests.sha256 -ne $artifact.sha256) { throw 'PyPI wheel metadata does not match the pinned SHA-256' }
    $opendataloaderWheel = Join-Path $downloadRoot $artifact.filename
    if ((Test-Path -LiteralPath $opendataloaderWheel) -and (Get-FileHash -LiteralPath $opendataloaderWheel -Algorithm SHA256).Hash -ne $artifact.sha256) {
        Remove-Item -LiteralPath $opendataloaderWheel -Force
    }
    if (-not (Test-Path -LiteralPath $opendataloaderWheel)) {
        Invoke-WebRequest -Uri $wheelInfo.url -OutFile $opendataloaderWheel -TimeoutSec 1800
    }
    if ((Get-FileHash -LiteralPath $opendataloaderWheel -Algorithm SHA256).Hash -ne $artifact.sha256) { throw 'Downloaded OpenDataLoader wheel SHA-256 mismatch' }

    if ($JavaHome) {
        $javaExe = Join-Path $JavaHome 'bin\java.exe'
        if (-not (Test-Path -LiteralPath $javaExe)) { throw 'JavaHome must contain bin\java.exe' }
    } else {
        $javaRoot = Join-Path $toolsRoot ("temurin-jre-" + $javaArtifact.version)
        $javaExe = Get-ChildItem -LiteralPath $javaRoot -Filter 'java.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
        if (-not $javaExe) {
            $javaZip = Join-Path $downloadRoot $javaArtifact.filename
            if ((Test-Path -LiteralPath $javaZip) -and (Get-FileHash -LiteralPath $javaZip -Algorithm SHA256).Hash -ne $javaArtifact.sha256) {
                Remove-Item -LiteralPath $javaZip -Force
            }
            if (-not (Test-Path -LiteralPath $javaZip)) {
                Invoke-WebRequest -Uri $javaArtifact.url -OutFile $javaZip -TimeoutSec 1800
            }
            if ((Get-FileHash -LiteralPath $javaZip -Algorithm SHA256).Hash -ne $javaArtifact.sha256) { throw 'Downloaded Java archive SHA-256 mismatch' }
            New-Item -ItemType Directory -Path $javaRoot -Force | Out-Null
            Expand-Archive -LiteralPath $javaZip -DestinationPath $javaRoot -Force
            $javaExe = Get-ChildItem -LiteralPath $javaRoot -Filter 'java.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
            if (-not $javaExe) { throw 'Java executable was not found after extraction' }
        }
        $JavaHome = Split-Path -Parent (Split-Path -Parent $javaExe)
    }
    $env:PATH = (Join-Path $JavaHome 'bin') + ';' + $env:PATH
}
if (Test-Path -LiteralPath $envRoot) {
    if (-not $Resume) { throw "Refusing to overwrite an existing environment: $envRoot. Use -Resume only for an interrupted recovery environment." }
} else {
    & $UvExe venv $envRoot --python $PythonExe
    if ($LASTEXITCODE -ne 0) { throw 'venv creation failed' }
}
$targetPython = Join-Path $envRoot 'Scripts/python.exe'
$arguments = @('pip','install','--python',$targetPython,'--requirements',(Join-Path $PSScriptRoot "locks/$Component.txt"))
if ($Component -in @('docling-2.114.0','docling-2.115.0','mineru-3.4.4')) {
    # Limit the PyTorch index to CUDA packages. Its mirrored generic packages may
    # lag PyPI and must not shadow the exact versions in the captured lock.
    $cudaPackages = @(Get-Content -LiteralPath (Join-Path $PSScriptRoot "locks/$Component.txt") | Where-Object { $_ -match '^(torch|torchvision|torchaudio)==' })
    & $UvExe pip install --python $targetPython --no-deps --index-url 'https://download.pytorch.org/whl/cu128' @cudaPackages
    if ($LASTEXITCODE -ne 0) { throw 'CUDA wheel installation failed' }
    # The captured file includes all installed distributions; pip check below
    # validates completeness instead of silently selecting new transitive versions.
    $arguments += '--no-deps'
}
& $UvExe @arguments
if ($LASTEXITCODE -ne 0) { throw "Dependency restore failed for $Component; keep the original environment" }
if ($Component -eq 'opendataloader') {
    & $UvExe pip install --python $targetPython --no-deps --reinstall $opendataloaderWheel
    if ($LASTEXITCODE -ne 0) { throw 'Original wheel installation failed' }
}
if ($Component -eq 'core') {
    & $UvExe pip install --python $targetPython --no-deps -e $projectRoot
    if ($LASTEXITCODE -ne 0) { throw 'Project installation failed' }
}
& $UvExe pip check --python $targetPython
if ($LASTEXITCODE -ne 0) { throw 'Dependency consistency check failed' }
Write-Output "Restored $Component. Models and sample inference must be validated separately before deleting originals."
