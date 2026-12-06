$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$aliases = @{
    scripts = 'operations/tools'; tests = 'operations/tests'; admin_api = 'operations/admin_api'
    frameworks = 'pipeline/frameworks'; 'web-admin' = 'operations/web-admin'; output = 'pipeline/data/output'
}
foreach ($name in $aliases.Keys) {
    $target = [IO.Path]::GetFullPath((Join-Path $root $aliases[$name]))
    if (-not $target.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Alias target escaped project' }
    $alias = Join-Path $root $name
    if (Test-Path -LiteralPath $alias) {
        $item = Get-Item -LiteralPath $alias -Force
        if ($item.LinkType -ne 'Junction' -or [IO.Path]::GetFullPath($item.Target) -ne $target) { throw "Unexpected existing alias: $alias" }
        continue
    }
    New-Item -ItemType Directory -Path $target -Force | Out-Null
    New-Item -ItemType Junction -Path $alias -Target $target | Out-Null
}
