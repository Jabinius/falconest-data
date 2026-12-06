[CmdletBinding()]
param(
    [string[]]$Cases,
    [string[]]$Frameworks,
    [string[]]$Mode,
    [string[]]$Profile,
    [string]$OutputRoot,
    [switch]$Execute
)
$target = Join-Path $PSScriptRoot "operations\tools\benchmark.ps1"
$params = @{}
foreach ($name in @("Cases", "Frameworks", "Mode", "Profile")) { $value = Get-Variable $name -ValueOnly; if ($value) { $params[$name] = $value } }
if ($OutputRoot) { $params.OutputRoot = $OutputRoot }
if ($Execute) { $params.Execute = $true }
& $target @params
exit $LASTEXITCODE
