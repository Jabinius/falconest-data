$ErrorActionPreference = "Stop"
$script:ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$script:RootPython = Join-Path $script:ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $script:RootPython -PathType Leaf)) {
    throw "Project environment is missing. Run operations/tools/install-local.ps1 first: $script:RootPython"
}
