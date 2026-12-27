param([int]$Port = 8010)

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$base = "http://127.0.0.1:$Port"
$url = "$base/"

# Reuse an already running instance instead of failing on a busy port.
try {
    $health = Invoke-RestMethod -Uri "$base/health" -TimeoutSec 2
    if ($health.status) {
        Write-Output "Service already running: $url"
        Start-Process $url
        exit 0
    }
} catch { }

New-Item -ItemType Directory -Force -Path (Join-Path $root 'tmp\viz_runtime') | Out-Null
$env:TEMP = Join-Path $root 'tmp\viz_runtime'
$env:TMP = $env:TEMP

if (-not (Test-Path (Join-Path $root 'output\report.html'))) {
    Write-Output "Report missing; run: python -m apps.report.cli"
}

$browser = Start-Job -ScriptBlock {
    param($Base, $Url)
    for ($i = 0; $i -lt 80; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            Invoke-RestMethod -Uri "$Base/health" -TimeoutSec 2 | Out-Null
            Start-Process $Url
            break
        } catch { }
    }
} -ArgumentList $base, $url

Write-Output "Entry:        $url"
Write-Output "Report:       $base/report"
Write-Output "Diagnostics:  $base/diagnostics"
Write-Output "Pipeline:     $base/pipeline"
Write-Output "Data explorer:$base/data-explorer"
Write-Output ""

try {
    python -m uvicorn apps.api.app:app --host 127.0.0.1 --port $Port
} finally {
    Stop-Job $browser -ErrorAction SilentlyContinue
    Remove-Job $browser -Force -ErrorAction SilentlyContinue
}
