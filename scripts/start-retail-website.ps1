# Local website; uses the same dataset as the daily worker.
$ErrorActionPreference = 'Stop'
$retailRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'retail-data-config.ps1')
$retailPython = Join-Path $retailRoot '.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $retailDatabase)) { throw 'Active dataset is missing. Nothing was initialized.' }
if (Get-NetTCPConnection -LocalPort 8003 -State Listen -ErrorAction SilentlyContinue) { throw 'Port 8003 is already in use. Inspect the existing server before starting another.' }
$env:RETAILOPS_BUSINESS_DATABASE = Join-Path $retailRoot '.retailops/four-module/planning.db'
Set-Location -LiteralPath $retailRoot
& $retailPython -u -m app.live_demo launch --database $retailDatabase --port 8003
exit $LASTEXITCODE
