[CmdletBinding()]
param(
    [int]$WebPort = 3001,
    [int]$ApiPort = 8790,
    [switch]$Open
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$RuntimeDirectory = Join-Path $ProjectRoot "operations\web-admin\.runtime"
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$WebRoot = Join-Path $ProjectRoot "operations\web-admin"

# Some managed PowerShell launchers expose both PATH and Path in the process
# environment.  Windows treats those names case-insensitively, and
# Start-Process rejects the duplicate key while building its child environment.
# Normalize it once before spawning the API and web children.
$PathValue = [Environment]::GetEnvironmentVariable("PATH", "Process")
Remove-Item Env:Path -ErrorAction SilentlyContinue
$env:PATH = $PathValue

if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Project Python environment is missing: $Python"
}
if (-not (Test-Path -LiteralPath (Join-Path $WebRoot "node_modules") -PathType Container)) {
    throw "Web dependencies are missing. Install them in operations\web-admin with pnpm install."
}

$Vinext = Join-Path $WebRoot "node_modules\.bin\vinext.cmd"
if (-not (Test-Path -LiteralPath $Vinext -PathType Leaf)) {
    throw "vinext.cmd was not found. Install web-admin dependencies first."
}

New-Item -ItemType Directory -Path $RuntimeDirectory -Force | Out-Null
$env:FALCONEST_ADMIN_PORT = [string]$ApiPort
$ApiProcess = $null
$WebProcess = $null

function Stop-OwnedProcessTree {
    param([AllowNull()][System.Diagnostics.Process]$Process)
    if (-not $Process -or $Process.HasExited) { return }
    $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($Process.Id)" -ErrorAction SilentlyContinue
    foreach ($child in $children) {
        $childProcess = Get-Process -Id $child.ProcessId -ErrorAction SilentlyContinue
        Stop-OwnedProcessTree -Process $childProcess
    }
    Stop-Process -Id $Process.Id -Force -ErrorAction SilentlyContinue
}

try {
    $ApiProcess = Start-Process `
        -FilePath $Python `
        -ArgumentList @("-m", "operations.admin_api.app") `
        -WorkingDirectory $ProjectRoot `
        -RedirectStandardOutput (Join-Path $RuntimeDirectory "api.stdout.log") `
        -RedirectStandardError (Join-Path $RuntimeDirectory "api.stderr.log") `
        -WindowStyle Hidden `
        -PassThru

    # Launch through cmd.exe so the .cmd shim resolves relative to the relocated
    # operations/web-admin directory on Windows.  Directly starting a .cmd file
    # can make PowerShell resolve the old pre-migration junction target.
    $WebCommand = 'cd /d "' + $WebRoot + '" && node_modules\.bin\vinext.cmd dev --host 127.0.0.1 --port ' + [string]$WebPort
    $WebProcess = Start-Process `
        -FilePath $env:ComSpec `
        -ArgumentList @("/d", "/c", $WebCommand) `
        -WorkingDirectory $WebRoot `
        -RedirectStandardOutput (Join-Path $RuntimeDirectory "web.stdout.log") `
        -RedirectStandardError (Join-Path $RuntimeDirectory "web.stderr.log") `
        -WindowStyle Hidden `
        -PassThru

    $Deadline = (Get-Date).AddSeconds(60)
    $Health = $null
    $Web = $null
    $WebHealth = $null
    $Summary = $null
    do {
        try {
            $Health = Invoke-RestMethod -Uri "http://127.0.0.1:$ApiPort/health" -TimeoutSec 2
            $Web = Invoke-WebRequest -Uri "http://127.0.0.1:$WebPort/" -UseBasicParsing -TimeoutSec 2
            $WebHealth = Invoke-RestMethod -Uri "http://127.0.0.1:$WebPort/admin-api/health" -TimeoutSec 2
            $Summary = Invoke-RestMethod -Uri "http://127.0.0.1:$WebPort/admin-api/api/v1/console/summary" -TimeoutSec 5
        } catch {
            Start-Sleep -Milliseconds 500
        }
    } until ((
        $Health.status -eq "ok" -and
        $Web.StatusCode -eq 200 -and
        $WebHealth.status -eq "ok" -and
        $Summary.schema_version -eq "console-summary-v1"
    ) -or (Get-Date) -gt $Deadline)

    if (
        $Health.status -ne "ok" -or
        $Web.StatusCode -ne 200 -or
        $WebHealth.status -ne "ok" -or
        $Summary.schema_version -ne "console-summary-v1"
    ) {
        throw "Admin services did not become ready. Inspect operations\web-admin\.runtime logs."
    }

    Write-Host "Falconest Doc Ops is ready:" -ForegroundColor Green
    Write-Host "  Web: http://127.0.0.1:$WebPort/"
    Write-Host "  API: http://127.0.0.1:$ApiPort/docs"
    Write-Host "Press Ctrl+C to stop both processes."
    if ($Open) {
        Start-Process "http://127.0.0.1:$WebPort/" | Out-Null
    }

    while (-not $ApiProcess.HasExited -and -not $WebProcess.HasExited) {
        Start-Sleep -Seconds 1
    }
    throw "One of the admin processes exited unexpectedly."
} finally {
    Stop-OwnedProcessTree -Process $WebProcess
    Stop-OwnedProcessTree -Process $ApiProcess
}
