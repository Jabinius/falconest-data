[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$InputDocx,

    [Parameter(Mandatory = $true)]
    [string]$OutputPdf
)

$ErrorActionPreference = 'Stop'
$inputPath = [System.IO.Path]::GetFullPath($InputDocx)
$outputPath = [System.IO.Path]::GetFullPath($OutputPdf)
if (-not (Test-Path -LiteralPath $inputPath -PathType Leaf)) {
    throw "Input DOCX does not exist: $inputPath"
}
if ([System.IO.Path]::GetExtension($inputPath).ToLowerInvariant() -notin @('.docx', '.docm')) {
    throw "Input must be DOCX or DOCM: $inputPath"
}
if (Test-Path -LiteralPath $outputPath) {
    throw "Refusing to overwrite an existing PDF: $outputPath"
}
$parent = Split-Path -Parent $outputPath
New-Item -ItemType Directory -Path $parent -Force | Out-Null

$app = $null
$doc = $null
try {
    $app = New-Object -ComObject KWPS.Application
    $app.Visible = $false
    try { $app.DisplayAlerts = 0 } catch { }
    $doc = $app.Documents.Open($inputPath, $false, $true)
    # 17 is the WPS/Word fixed-format PDF export value.
    $doc.ExportAsFixedFormat($outputPath, 17, $false)
}
finally {
    if ($doc) {
        try { $doc.Close($false) } catch { }
    }
    if ($app) {
        try { $app.Quit() } catch { }
    }
    if ($doc) {
        try { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($doc) } catch { }
    }
    if ($app) {
        try { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app) } catch { }
    }
}

if (-not (Test-Path -LiteralPath $outputPath -PathType Leaf)) {
    throw "WPS did not create the requested PDF: $outputPath"
}
$file = Get-Item -LiteralPath $outputPath
if ($file.Length -le 0) {
    throw "WPS created an empty PDF: $outputPath"
}
$inputHash = (Get-FileHash -LiteralPath $inputPath -Algorithm SHA256).Hash.ToLowerInvariant()
$outputHash = (Get-FileHash -LiteralPath $outputPath -Algorithm SHA256).Hash.ToLowerInvariant()
[pscustomobject]@{
    schema_version = 'falconest-docx-wps-render-1.0'
    status = 'PASS'
    renderer = 'WPS.KWPS.Application.ExportAsFixedFormat'
    input_docx = $inputPath
    input_sha256 = $inputHash
    output_pdf = $outputPath
    output_sha256 = $outputHash
    output_bytes = $file.Length
    generated_at = [DateTime]::UtcNow.ToString('o')
    claim_boundary = 'Windows WPS visual-render evidence only; this does not prove LibreOffice, macOS, Safari, native OMML, or PDF pixel equivalence.'
} | ConvertTo-Json -Depth 5
