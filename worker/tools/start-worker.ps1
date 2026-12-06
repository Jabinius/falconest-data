[CmdletBinding()]
param(
    [ValidateSet(
        "Start", "Stop", "Restart", "Status", "Check", "Once",
        "TaskStart", "TaskStop", "TaskStatus", "TaskUninstall"
    )]
    [string]$Action = "Start",
    [string]$Config
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

if (-not $Config) {
    $Config = Join-Path $ProjectRoot "worker\config\worker.local.yaml"
}
$Config = [System.IO.Path]::GetFullPath($Config)

$RuntimeRoot = Join-Path $ProjectRoot ".runtime\worker"
$PidFile = Join-Path $RuntimeRoot "worker.pid"
$StdoutLog = Join-Path $RuntimeRoot "worker.stdout.log"
$StderrLog = Join-Path $RuntimeRoot "worker.stderr.log"
$ScheduledTaskName = "FalconestDocumentWorker"

function ConvertTo-CommandLineArgument {
    param([Parameter(Mandatory)][string]$Value)
    return '"' + $Value.Replace('"', '\"') + '"'
}

function Assert-Config {
    if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) {
        throw @"
Worker configuration is missing:
  $Config

Create it first:
  Copy-Item .\worker\config\worker.local.example.yaml .\worker\config\worker.local.yaml
"@
    }
    $effectiveLines = Get-Content -LiteralPath $Config -Encoding UTF8 |
        Where-Object { $_ -notmatch "^\s*#" }
    $effectiveContent = $effectiveLines -join [Environment]::NewLine
    if ($effectiveContent -match "CHANGE_ME") {
        throw "Worker configuration still contains CHANGE_ME placeholders: $Config"
    }
}

function Get-RecordedWorkerProcess {
    if (-not (Test-Path -LiteralPath $PidFile -PathType Leaf)) {
        return $null
    }
    $rawPid = (Get-Content -LiteralPath $PidFile -Raw).Trim()
    if ($rawPid -notmatch "^\d+$") {
        return $null
    }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $rawPid" `
        -ErrorAction SilentlyContinue
    if (-not $process) {
        return $null
    }
    $commandLine = [string]$process.CommandLine
    if (
        $commandLine -notmatch "worker\.cli" -or
        $commandLine.IndexOf(
            $Config,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -lt 0
    ) {
        throw "PID file points to a process that is not this Falconest Worker: $rawPid"
    }
    return $process
}

function Remove-StalePidFile {
    $process = Get-RecordedWorkerProcess
    if (-not $process -and (Test-Path -LiteralPath $PidFile -PathType Leaf)) {
        Remove-Item -LiteralPath $PidFile -Force
    }
}

function Invoke-WorkerCheck {
    Assert-Config
    & $RootPython -m worker.cli --config $Config --check
    if ($LASTEXITCODE -ne 0) {
        throw "Worker 0.4.0 / queue protocol 2.0 readiness check failed."
    }
}

function Start-Worker {
    Assert-Config
    New-Item -ItemType Directory -Path $RuntimeRoot -Force | Out-Null
    Remove-StalePidFile
    $existing = Get-RecordedWorkerProcess
    if ($existing) {
        Write-Host "Falconest Worker is already running. PID=$($existing.ProcessId)"
        return
    }

    Invoke-WorkerCheck

    $arguments = @(
        "-m",
        "worker.cli",
        "--config",
        $Config,
        "--stdout-log",
        $StdoutLog,
        "--stderr-log",
        $StderrLog
    )
    $quotedArguments = $arguments | ForEach-Object {
        '"' + ([string]$_).Replace('"', '\"') + '"'
    }
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $RootPython
    $startInfo.Arguments = $quotedArguments -join " "
    $startInfo.WorkingDirectory = $ProjectRoot
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true

    # Some managed launch environments contain both Path and PATH. PowerShell
    # Start-Process treats those as duplicate keys on Windows and aborts. Rebuild
    # a case-insensitive child environment before starting the long-lived Worker.
    # On Windows PowerShell 5.1 the first access lazily initializes this
    # collection and can return null; the second access returns the dictionary.
    $null = $startInfo.EnvironmentVariables
    $childEnvironment = $startInfo.EnvironmentVariables
    $childEnvironment.Clear()
    $processEnvironment = [System.Environment]::GetEnvironmentVariables(
        [System.EnvironmentVariableTarget]::Process
    )
    $pathParts = New-Object System.Collections.Generic.List[string]
    foreach ($name in $processEnvironment.Keys) {
        if ([string]$name -ieq "Path") {
            $value = [string]$processEnvironment[$name]
            if ($value) {
                $pathParts.Add($value)
            }
        } else {
            $childEnvironment[[string]$name] = [string]$processEnvironment[$name]
        }
    }
    $childEnvironment["Path"] = ($pathParts | Select-Object -Unique) -join ";"

    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $startInfo
    if (-not $process.Start()) {
        throw "Failed to create the Falconest Worker process."
    }

    Set-Content -LiteralPath $PidFile -Value $process.Id -Encoding ASCII
    Start-Sleep -Seconds 2
    $process.Refresh()
    if ($process.HasExited) {
        Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
        $tail = Get-Content -LiteralPath $StderrLog -Tail 40 -ErrorAction SilentlyContinue
        throw "Falconest Worker exited during startup.`n$($tail -join [Environment]::NewLine)"
    }

    Write-Host "Falconest Worker 0.4.0 / queue protocol 2.0 started."
    Write-Host "PID:    $($process.Id)"
    Write-Host "Config: $Config"
    Write-Host "Logs:   $RuntimeRoot"
}

function Stop-Worker {
    Remove-StalePidFile
    $process = Get-RecordedWorkerProcess
    if (-not $process) {
        Write-Host "Falconest Worker is not running."
        return
    }

    $children = Get-CimInstance Win32_Process |
        Where-Object { $_.ParentProcessId -eq $process.ProcessId }
    foreach ($child in $children) {
        Stop-Process -Id $child.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Stop-Process -Id $process.ProcessId -Force
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    Write-Host "Falconest Worker stopped. PID=$($process.ProcessId)"
}

function Show-WorkerStatus {
    Remove-StalePidFile
    $process = Get-RecordedWorkerProcess
    if ($process) {
        Write-Host "STATUS: RUNNING"
        Write-Host "PID:    $($process.ProcessId)"
        Write-Host "Config: $Config"
        Write-Host "Logs:   $RuntimeRoot"
    } else {
        Write-Host "STATUS: STOPPED"
        Write-Host "Config: $Config"
    }
}

function Get-WorkerTask {
    return Get-ScheduledTask -TaskName $ScheduledTaskName `
        -ErrorAction SilentlyContinue
}

function Install-WorkerTask {
    Assert-Config
    Invoke-WorkerCheck
    New-Item -ItemType Directory -Path $RuntimeRoot -Force | Out-Null
    $taskArguments = @(
        "-m",
        "worker.cli",
        "--config",
        $Config,
        "--stdout-log",
        $StdoutLog,
        "--stderr-log",
        $StderrLog
    ) | ForEach-Object { ConvertTo-CommandLineArgument ([string]$_) }

    $action = New-ScheduledTaskAction `
        -Execute $RootPython `
        -Argument ($taskArguments -join " ") `
        -WorkingDirectory $ProjectRoot
    $userId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $userId
    $principal = New-ScheduledTaskPrincipal `
        -UserId $userId `
        -LogonType Interactive `
        -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet `
        -MultipleInstances IgnoreNew `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -StartWhenAvailable
    Register-ScheduledTask `
        -TaskName $ScheduledTaskName `
        -Action $action `
        -Trigger $trigger `
        -Principal $principal `
        -Settings $settings `
        -Description "Falconest Worker 0.4.0; queue protocol 2.0; output protocol 3.0.1" `
        -Force | Out-Null
}

function Start-WorkerTask {
    Install-WorkerTask
    Start-ScheduledTask -TaskName $ScheduledTaskName
    Start-Sleep -Seconds 4
    $task = Get-WorkerTask
    if (-not $task -or $task.State -ne "Running") {
        $tail = Get-Content -LiteralPath $StderrLog -Tail 40 `
            -ErrorAction SilentlyContinue
        throw "Scheduled Worker did not remain running.`n$($tail -join [Environment]::NewLine)"
    }
    Write-Host "Falconest Worker scheduled task is running."
    Write-Host "Task:   $ScheduledTaskName"
    Write-Host "Config: $Config"
    Write-Host "Logs:   $RuntimeRoot"
}

function Stop-WorkerTask {
    $task = Get-WorkerTask
    if (-not $task) {
        Write-Host "Falconest Worker scheduled task is not installed."
        return
    }
    Stop-ScheduledTask -TaskName $ScheduledTaskName
    Write-Host "Falconest Worker scheduled task stopped."
}

function Show-WorkerTaskStatus {
    $task = Get-WorkerTask
    if (-not $task) {
        Write-Host "TASK STATUS: NOT INSTALLED"
        return
    }
    $info = Get-ScheduledTaskInfo -TaskName $ScheduledTaskName
    Write-Host "TASK STATUS: $($task.State)"
    Write-Host "Task:        $ScheduledTaskName"
    Write-Host "Last result: $($info.LastTaskResult)"
    Write-Host "Last run:    $($info.LastRunTime)"
    Write-Host "Config:      $Config"
    Write-Host "Logs:        $RuntimeRoot"
}

switch ($Action) {
    "Start" {
        Start-Worker
    }
    "Stop" {
        Stop-Worker
    }
    "Restart" {
        Stop-Worker
        Start-Worker
    }
    "Status" {
        Show-WorkerStatus
    }
    "Check" {
        Invoke-WorkerCheck
    }
    "Once" {
        Invoke-WorkerCheck
        & $RootPython -m worker.cli --config $Config --once
        exit $LASTEXITCODE
    }
    "TaskStart" {
        Start-WorkerTask
    }
    "TaskStop" {
        Stop-WorkerTask
    }
    "TaskStatus" {
        Show-WorkerTaskStatus
    }
    "TaskUninstall" {
        Stop-WorkerTask
        Unregister-ScheduledTask -TaskName $ScheduledTaskName `
            -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "Falconest Worker scheduled task uninstalled."
    }
}
