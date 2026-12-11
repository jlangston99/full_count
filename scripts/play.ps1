# Start the game (if it is not already running) and open it in the browser.
# Desktop shortcut target. Press Enter in this window when you are done playing.
# Servers this launch started are stopped then. A game that was already running is left alone.

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root '.venv\Scripts\python.exe'
$Frontend = Join-Path $Root 'frontend'
$GameUrl = 'http://localhost:5173/'
$HealthUrl = 'http://127.0.0.1:8000/api/health'

function Test-PortListening {
    param([int]$Port)
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    return [bool]$conn
}

function Test-UrlReady {
    param([string]$Url)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
        return $response.StatusCode -eq 200
    } catch {
        return $false
    }
}

function Stop-ProcessTree {
    param([int]$ProcessId)
    $children = Get-CimInstance Win32_Process | Where-Object { $_.ParentProcessId -eq $ProcessId }
    foreach ($child in $children) {
        Stop-ProcessTree -ProcessId $child.ProcessId
    }
    Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
}

if (-not (Test-Path $Python)) {
    Write-Host "Missing $Python"
    Write-Host 'From the project folder, create the virtual environment and install dependencies first.'
    Read-Host 'Press Enter to close'
    exit 1
}

$startedApi = $null
$startedUi = $null

if (-not (Test-PortListening -Port 8000)) {
    Write-Host 'Starting the game...'
    $startedApi = Start-Process -FilePath $Python -ArgumentList @(
        '-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', '8000'
    ) -WorkingDirectory $Root -WindowStyle Hidden -PassThru
}

if (-not (Test-PortListening -Port 5173)) {
    Write-Host 'Starting the window...'
    $startedUi = Start-Process -FilePath 'npm.cmd' -ArgumentList @('run', 'dev') -WorkingDirectory $Frontend -WindowStyle Hidden -PassThru
}

if (-not $startedApi -and -not $startedUi -and (Test-UrlReady -Url $GameUrl) -and (Test-UrlReady -Url $HealthUrl)) {
    Start-Process $GameUrl
    Write-Host 'The game was already running. Opened it in your browser.'
    exit 0
}

Write-Host 'Waiting for the game to be ready...'
$deadline = (Get-Date).AddMinutes(4)
$ready = $false
while ((Get-Date) -lt $deadline) {
    if ((Test-UrlReady -Url $HealthUrl) -and (Test-UrlReady -Url $GameUrl)) {
        $ready = $true
        break
    }
    Start-Sleep -Seconds 2
}

if (-not $ready) {
    Write-Host 'The game did not finish starting.'
    Write-Host 'If a previous start was interrupted, quit any leftover Baseball Sim windows and try again.'
    if ($startedApi) { Stop-ProcessTree -ProcessId $startedApi.Id }
    if ($startedUi) { Stop-ProcessTree -ProcessId $startedUi.Id }
    Read-Host 'Press Enter to close'
    exit 1
}

Start-Process $GameUrl
Write-Host ''
Write-Host 'The game is open in your browser.'
Write-Host 'Press Enter here when you are done. That stops the game this shortcut started.'
Read-Host

if ($startedApi) { Stop-ProcessTree -ProcessId $startedApi.Id }
if ($startedUi) { Stop-ProcessTree -ProcessId $startedUi.Id }
Write-Host 'Stopped.'
