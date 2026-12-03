# Local simulated activity only. Run with the current user's permissions.
$ErrorActionPreference = 'Stop'
$retailRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'retail-data-config.ps1')
$retailPython = Join-Path $retailRoot '.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $retailDatabase) -or !(Test-Path -LiteralPath $retailPython)) {
    throw 'Existing seasonal database and virtual environment are required. Nothing was initialized.'
}
$retailMutex = New-Object System.Threading.Mutex($false, 'Local\RetailOpsSeasonalDataWorker')
$retailOwned = $false
try {
    try { $retailOwned = $retailMutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $retailOwned = $true }
    if (!$retailOwned) { exit 0 }
    # Also respect workers started manually outside this launcher.
    $retailExisting = Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^python(w)?\.exe$' -and $_.CommandLine -match 'app\.live_demo\s+worker' -and
        $_.CommandLine -match [regex]::Escape($retailDatabase)
    }
    if ($retailExisting) { exit 0 }
    Set-Location -LiteralPath $retailRoot
    $retailLog = Join-Path (Split-Path -Parent $retailDatabase) 'daily-worker.log'
    & $retailPython -u -m app.live_demo worker --database $retailDatabase --intraday --interval 60 --max-slots 100 >> $retailLog 2>&1
    exit $LASTEXITCODE
} finally {
    if ($retailOwned) { $retailMutex.ReleaseMutex() }
    $retailMutex.Dispose()
}
