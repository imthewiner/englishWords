# Start englishWords: FastAPI + frontend in one process, then open the browser.
# Designed to be launched from a desktop shortcut; all paths are resolved from this file.
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$logDir = Join-Path $root '_work'
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}
$stdoutLog = Join-Path $logDir 'server.out.log'
$stderrLog = Join-Path $logDir 'server.err.log'
$pidFile = Join-Path $logDir 'server.pid'
$baseUrl = 'http://127.0.0.1:8000/'
$healthUrl = 'http://127.0.0.1:8000/api/health'

function Show-LaunchError([string]$message) {
    Write-Host $message -ForegroundColor Red
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show(
            $message,
            'englishWords',
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error
        ) | Out-Null
    } catch {
        # If Windows Forms is unavailable, the console output is the only report.
    }
}

function Test-Service {
    try {
        $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
        return ($health.ok -eq $true)
    } catch {
        return $false
    }
}

function Open-App {
    Start-Process $baseUrl
}

if (Test-Service) {
    Write-Host 'englishWords is already running. Opening the browser.'
    Open-App
    exit 0
}

$portBusy = $false
try {
    $listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($listener) { $portBusy = $true }
} catch {
    $portBusy = $false
}

if ($portBusy) {
    Write-Host 'Port 8000 is already in use. Waiting for the existing service...'
    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Service) {
            $ready = $true
            break
        }
    }
    if ($ready) {
        Open-App
        exit 0
    }
    Show-LaunchError("Port 8000 is occupied, but /api/health is not ready.`nLog: $stderrLog")
    exit 1
}

$py = Get-Command py -ErrorAction SilentlyContinue
$pythonExe = $null
if ($py) {
    $candidate = & $py.Source -3.13 -c "import sys; print(sys.executable)" 2>$null
    if ($candidate) {
        $pythonExe = ([string]$candidate).Trim()
    }
}
if (-not $pythonExe) {
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) { $pythonExe = $python.Source }
}
if (-not $pythonExe -or -not (Test-Path -LiteralPath $pythonExe)) {
    Show-LaunchError('Python 3.13 was not found. Install Python or run: py -3.13 -m uvicorn backend.app:app')
    exit 1
}

$arguments = @(
    '-m', 'uvicorn', 'backend.app:app',
    '--port', '8000',
    '--host', '127.0.0.1'
)

Write-Host "Starting englishWords from $root ..."
$process = Start-Process -FilePath $pythonExe `
    -ArgumentList $arguments `
    -WorkingDirectory $root `
    -WindowStyle Hidden `
    -RedirectStandardOutput $stdoutLog `
    -RedirectStandardError $stderrLog `
    -PassThru
Set-Content -Path $pidFile -Value $process.Id -Encoding ASCII

$ready = $false
for ($i = 0; $i -lt 45; $i++) {
    Start-Sleep -Seconds 1
    if (Test-Service) {
        $ready = $true
        break
    }
}

if (-not $ready) {
    Show-LaunchError("The server did not become ready.`nSee log: $stderrLog")
    exit 1
}

Open-App
exit 0
