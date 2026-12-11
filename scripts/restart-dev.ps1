# =============================================================================
# FILE GUIDE — restart-dev.ps1 (one-command full restart)
# =============================================================================
# What this script does:
#   Fully restarts the local game stack from any terminal: stops ports 8000/5173,
#   ootp-* jobs, orphaned uvicorn/spawn workers, and stale *.schema.lock files,
#   then launches start-dev.ps1 (stable defaults: no uvicorn --reload, auto-restart).
#
# Who runs it:
#   From the project root when the game has stalled or servers are wedged:
#     .\scripts\restart-dev.ps1
#     .\scripts\restart-dev.ps1 -SkipFrontendBuild
#     .\scripts\restart-dev.ps1 -Reload
#
# Note:
#   If start-dev.ps1 is already running as the foreground supervisor, prefer
#   pressing [R] in that window instead (same kill + relaunch, no second shell).
# =============================================================================

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Stop-ListenersOnPort {
    param([int]$Port)
    $pattern = "[:.]$Port\s+.*LISTENING"
    $pids = New-Object 'System.Collections.Generic.HashSet[int]'
    foreach ($line in (netstat -ano | Select-String $pattern)) {
        if ("$line" -match '\s+(\d+)\s*$') {
            [void]$pids.Add([int]$Matches[1])
        }
    }
    foreach ($procId in $pids) {
        if ($procId -le 0) { continue }
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    }
}

function Stop-ProjectPythonServers {
    Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -and (
            $_.CommandLine -like '*uvicorn backend.main:app*' -or
            $_.CommandLine -like '*multiprocessing.spawn*spawn_main*'
        )
    } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

function Clear-SchemaLocks {
    # Force-clear on cold restart (SIM-461) — do not leave orphan locks for init_db.
    $roots = @(
        (Join-Path $Root 'saves'),
        (Join-Path $Root 'templates')
    )
    $removed = 0
    foreach ($dir in $roots) {
        if (-not (Test-Path $dir)) { continue }
        Get-ChildItem -Path $dir -Filter '*.schema.lock' -File -ErrorAction SilentlyContinue | ForEach-Object {
            Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue
            $removed++
        }
        Get-ChildItem -Path $dir -Filter '*.sim.schema.lock' -File -ErrorAction SilentlyContinue | ForEach-Object {
            Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue
            $removed++
        }
    }
    if ($removed -gt 0) {
        Write-Host "Cleared $removed stale schema lock file(s)." -ForegroundColor DarkYellow
    }
}

function Test-PortListening {
    param([int]$Port)
    $pattern = "[:.]$Port\s+.*LISTENING"
    return [bool](netstat -ano | Select-String $pattern | Select-Object -First 1)
}

function Wait-PortFree {
    param(
        [int]$Port,
        [int]$TimeoutSec = 15
    )
    $deadline = (Get-Date).AddSeconds([Math]::Max(1, $TimeoutSec))
    while ((Get-Date) -lt $deadline) {
        if (-not (Test-PortListening -Port $Port)) {
            return $true
        }
        Start-Sleep -Milliseconds 200
    }
    if (Test-PortListening -Port $Port) {
        Write-Host "Warning: port $Port still LISTENING after ${TimeoutSec}s — retrying kill." -ForegroundColor Yellow
        Stop-ListenersOnPort -Port $Port
        Start-Sleep -Milliseconds 400
        if (Test-PortListening -Port $Port) {
            Write-Host "Warning: port $Port still busy; start-dev may race the dying process." -ForegroundColor Yellow
            return $false
        }
    }
    return $true
}

Write-Host 'Restarting game (kill ports 8000/5173 + ootp jobs + schema locks, then start-dev)...' -ForegroundColor Cyan
Get-Job -Name 'ootp-*' -ErrorAction SilentlyContinue |
    Stop-Job -PassThru -ErrorAction SilentlyContinue |
    Remove-Job -Force -ErrorAction SilentlyContinue
Stop-ProjectPythonServers
Stop-ListenersOnPort -Port 8000
Stop-ListenersOnPort -Port 5173
[void](Wait-PortFree -Port 8000 -TimeoutSec 15)
[void](Wait-PortFree -Port 5173 -TimeoutSec 10)
Clear-SchemaLocks
Start-Sleep -Milliseconds 300

& (Join-Path $PSScriptRoot 'start-dev.ps1') @args
