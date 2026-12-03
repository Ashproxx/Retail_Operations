# Optional local email sign-in. The credential stays in this process and its server child.
param([int]$Port = 8004, [string]$Sender = 'projectmini2005@gmail.com')
$ErrorActionPreference = 'Stop'
$retailRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'retail-data-config.ps1')
$retailPython = Join-Path $retailRoot '.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $retailDatabase)) { throw 'Active dataset is missing. Nothing was initialized.' }
if (!(Test-Path -LiteralPath $retailPython)) { throw 'Project Python environment is missing.' }
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { throw "Port $Port is already in use. Choose a different -Port." }
Write-Host 'Use a Gmail App Password after enabling 2-Step Verification. Do not enter your account password.'
Write-Host 'Only the existing approved HR accounts can sign in. The sender address is not a user grant.'
$retailSecret = Read-Host 'Gmail App Password (hidden)' -AsSecureString
$retailNames = @('RETAILOPS_SMTP_HOST','RETAILOPS_SMTP_PORT','RETAILOPS_SMTP_USERNAME','RETAILOPS_SMTP_SENDER','RETAILOPS_SMTP_PASSWORD','RETAILOPS_BUSINESS_DATABASE')
$retailPrevious = @{}
foreach ($retailName in $retailNames) { $retailPrevious[$retailName] = [Environment]::GetEnvironmentVariable($retailName, 'Process') }
$retailPointer = [IntPtr]::Zero
$retailExit = 1
Push-Location -LiteralPath $retailRoot
try {
    $retailPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($retailSecret)
    $retailAppPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($retailPointer).Replace(' ', '')
    if ($retailAppPassword -notmatch '^[a-zA-Z]{16}$') { throw 'Expected a 16-letter Gmail App Password, not your account password.' }
    $env:RETAILOPS_SMTP_HOST = 'smtp.gmail.com'
    $env:RETAILOPS_SMTP_PORT = '587'
    $env:RETAILOPS_SMTP_USERNAME = $Sender
    $env:RETAILOPS_SMTP_SENDER = $Sender
    $env:RETAILOPS_SMTP_PASSWORD = $retailAppPassword
    $env:RETAILOPS_BUSINESS_DATABASE = Join-Path $retailRoot '.retailops/four-module/planning.db'
    & $retailPython -u -m app.live_demo launch --database $retailDatabase --port $Port --email-login
    $retailExit = $LASTEXITCODE
} finally {
    foreach ($retailName in $retailNames) { [Environment]::SetEnvironmentVariable($retailName, $retailPrevious[$retailName], 'Process') }
    if ($retailPointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($retailPointer) }
    $retailAppPassword = $null
    $retailSecret.Dispose()
    Pop-Location
}
exit $retailExit
