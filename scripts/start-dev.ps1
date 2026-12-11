# =============================================================================
# FILE GUIDE - start-dev.ps1 (Windows development launcher + supervisor)
# =============================================================================
# What this script does:
#   Starts ONE React frontend + ONE Python backend, then stays in the foreground
#   as a supervisor so you can Restart / Quit / flush Logs from the same terminal.
#   Stability defaults (prefer fewer forced R / restart-dev cycles):
#     - uvicorn WITHOUT --reload (pass -Reload to opt in)
#     - Auto-restart on job exit with backoff (pass -NoAutoRestart to opt out)
#     - HTTP health watch that waits through boot; does not kill a still-starting API
#     - Clears stale saves/*.schema.lock before each start/restart
#     - Single-instance: kills prior listeners on 8000/5173 + orphan uvicorn/spawn
#
# Who runs it:
#   Developers on Windows, from the project root:
#     .\scripts\start-dev.ps1
#     .\scripts\start-dev.ps1 -SkipFrontendBuild
#     .\scripts\start-dev.ps1 -Reload              # uvicorn --reload (less stable on Windows)
#     .\scripts\start-dev.ps1 -NoAutoRestart
#     .\scripts\start-dev.ps1 -NoHealthRestart
#   Cold restart from any terminal (kill + relaunch):
#     .\scripts\restart-dev.ps1
#   Recommended (SIM-434): open a Windows Terminal window running this script:
#     .\scripts\open-dev-wt.ps1
#
# Keys (while supervisor is running, when the host can bind console input):
#   R - restart backend + frontend
#   B - restart backend only
#   L - flush / print recent job logs
#   Q - quit (stop jobs and exit)
# Key intake prefers [Console]::KeyAvailable / ReadKey (SIM-413). If the host
# cannot poll keys (common in Cursor/VS Code integrated terminals), the banner
# warns and points at .\scripts\restart-dev.ps1.
#
# Crash evidence (SIM-463):
#   logs/dev-last-crash.txt — process vs health-probe class + last-activity context
#   logs/dev-last-activity.json — durable snapshot from last successful /api/health
#   Health-probe failures use Reason: health-probe-failed
# =============================================================================

param(
    [switch]$AutoRestart,       # deprecated alias: auto-restart is ON by default
    [switch]$NoAutoRestart,     # opt out of job-exit auto-restart
    [switch]$Reload,            # opt in to uvicorn --reload (default OFF for stability)
    [switch]$NoReload,          # deprecated alias: reload is already OFF by default
    [switch]$SkipFrontendBuild,
    [switch]$NoHealthRestart,
    [switch]$ProbeKeysOnly,
    [int]$HealthFailThreshold = 3,
    # Large v3.sim schema migrate can exceed 20s; grace covers cold boot only.
    [int]$HealthGraceSec = 90,
    [int]$HealthProbeSec = 3,
    [int]$HealthRestartCap = 5,
    # While a service has never answered healthy, extend grace up to this (still starting).
    [int]$BootWaitSec = 180,
    [int]$RestartBackoffSec = 2
)

# Resolve effective toggles (new flags win; old aliases remain harmless).
$script:UseAutoRestart = -not $NoAutoRestart.IsPresent
$script:UseReload = $Reload.IsPresent -and -not $NoReload.IsPresent

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$script:LogDir = Join-Path $Root 'logs'
$script:CrashLogPath = Join-Path $script:LogDir 'dev-last-crash.txt'
$script:ActivityLogPath = Join-Path $script:LogDir 'dev-last-activity.json'
$script:MaxCaptureLines = 80
$script:BackendRing = New-Object System.Collections.Generic.Queue[string]
$script:FrontendRing = New-Object System.Collections.Generic.Queue[string]
$script:BackendRestartsUsed = 0
$script:FrontendRestartsUsed = 0
$script:BackendHealthFails = 0
$script:FrontendHealthFails = 0
$script:LastBackendProbeOk = $null
$script:LastFrontendProbeOk = $null
$script:LastHealthProbeAt = $null
$script:LastHealthPayloadText = $null
$script:LastHealthPayloadAt = $null
$script:BackendHealthTripAt = $HealthFailThreshold
$script:GraceUntil = [datetime]::MinValue
$script:BootDeadline = [datetime]::MinValue
$script:BackendEverOk = $false
$script:FrontendEverOk = $false
$script:SuppressCrashPrompt = $false
$script:KeysAvailable = $false
$script:KeysUnavailableWarned = $false
$script:HealthUrl = 'http://127.0.0.1:8000/api/health'
$script:FrontendUrl = 'http://127.0.0.1:5173/'
$script:LastRestartAt = [datetime]::MinValue

function Add-RingLine {
    param(
        [System.Collections.Generic.Queue[string]]$Ring,
        [string]$Line
    )
    if ([string]::IsNullOrWhiteSpace($Line)) {
        return
    }
    $Ring.Enqueue($Line)
    while ($Ring.Count -gt $script:MaxCaptureLines) {
        [void]$Ring.Dequeue()
    }
}

function Set-BootGrace {
    param([ValidateSet('both', 'backend', 'frontend')][string]$Which = 'both')
    $now = Get-Date
    $script:GraceUntil = $now.AddSeconds([Math]::Max(0, $HealthGraceSec))
    $script:BootDeadline = $now.AddSeconds([Math]::Max($HealthGraceSec, $BootWaitSec))
    $script:LastHealthProbeAt = $null
    if ($Which -eq 'both' -or $Which -eq 'backend') {
        $script:BackendHealthFails = 0
        $script:BackendEverOk = $false
    }
    if ($Which -eq 'both' -or $Which -eq 'frontend') {
        $script:FrontendHealthFails = 0
        $script:FrontendEverOk = $false
    }
}

function Clear-SchemaLocks {
    # Force-clear on every restart path (SIM-461). Stale *.schema.lock after killed
    # uvicorn blocks the next init_db for ~30s then fails hard.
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
            Write-Host "Warning: port $Port still busy; new bind may race the dying process." -ForegroundColor Yellow
            return $false
        }
    }
    return $true
}

function Get-BackendCrashClass {
    # Classify boot failures so crash log / auto-restart can treat lock-timeout distinctly.
    $joined = ($script:BackendRing.ToArray() -join "`n")
    if ($joined -match 'Timed out (waiting for|acquiring) database schema migration') {
        return 'schema-lock-timeout'
    }
    if ($joined -match 'Schema migration lock timed out') {
        return 'schema-lock-timeout'
    }
    return $null
}

function Wait-RestartBackoff {
    # LastRestartAt starts at MinValue; elapsed can be ~6e10s. Use [double] Max so
    # PowerShell does not bind Max(Int32,Int32) and overflow on the huge negative remainder.
    $elapsed = ((Get-Date) - $script:LastRestartAt).TotalSeconds
    $need = [Math]::Max([double]0, [double]$RestartBackoffSec - $elapsed)
    if ($need -gt 0) {
        # Start-Sleep -Seconds is Int32; clamp after double Max (need is normally <= backoff).
        $sleepSec = [int][Math]::Min($need, [double][int]::MaxValue)
        Start-Sleep -Seconds $sleepSec
    }
    $script:LastRestartAt = Get-Date
}

function Format-ProbeStatus {
    param([object]$Ok)
    if ($null -eq $Ok) { return 'pending' }
    if ($Ok) { return 'ok' }
    return 'FAIL'
}

function Test-IdeIntegratedTerminal {
    # Cursor/VS Code set VSCODE_PID; Windows Terminal sets WT_SESSION.
    if (-not [string]::IsNullOrEmpty($env:WT_SESSION)) {
        return $false
    }
    return (
        -not [string]::IsNullOrEmpty($env:VSCODE_PID) -or
        -not [string]::IsNullOrEmpty($env:CURSOR_AGENT) -or
        $env:TERM_PROGRAM -eq 'vscode'
    )
}

function Test-ConsoleKeyInputAvailable {
    # Prefer Console API over Host.UI.RawUI - more reliable in Windows Terminal /
    # external PowerShell. Returns $false when stdin is redirected or no console.
    try {
        if (-not [Environment]::UserInteractive) {
            return $false
        }
        if ([Console]::IsInputRedirected) {
            return $false
        }
        # Probe: throws when there is no console or input cannot be polled.
        $null = [Console]::KeyAvailable
        return $true
    } catch {
        return $false
    }
}

function Read-SupervisorKeyChar {
    # Drain one Console key. Returns a single letter for R/B/L/Q, else $null.
    # Call only when Test-ConsoleKeyInputAvailable is $true.
    try {
        if (-not [Console]::KeyAvailable) {
            return $null
        }
        $key = [Console]::ReadKey($true)
    } catch {
        $script:KeysAvailable = $false
        return $null
    }
    $char = [string]$key.KeyChar
    if (-not $char -or $char -eq "`0") {
        switch ($key.Key) {
            ([ConsoleKey]::R) { $char = 'r' }
            ([ConsoleKey]::B) { $char = 'b' }
            ([ConsoleKey]::L) { $char = 'l' }
            ([ConsoleKey]::Q) { $char = 'q' }
            default { return $null }
        }
    }
    return $char
}

function Write-KeysUnavailableHint {
    Write-Host '  Keys unavailable in this terminal (Cursor/VS Code often cannot bind R/B).' -ForegroundColor Yellow
    Write-Host '  From another shell: .\scripts\restart-dev.ps1' -ForegroundColor Yellow
}

function Write-StoppedPrompt {
    param([Parameter(Mandatory = $true)][ValidateSet('backend', 'frontend')]$Which)
    if ($script:KeysAvailable) {
        if ($Which -eq 'backend') {
            Write-Host 'Backend stopped. Press [R] restart both, [B] backend only, [L] logs, [Q] quit.' -ForegroundColor Red
        } else {
            Write-Host 'Frontend stopped. Press [R] restart both, [L] logs, [Q] quit.' -ForegroundColor Red
        }
    } else {
        Write-Host "$Which stopped. Keys unavailable here - run .\scripts\restart-dev.ps1 from another shell." -ForegroundColor Red
    }
}

function Get-KeyOrRestartHint {
    # Short trailing hint used after restarts / cap messages.
    if ($script:KeysAvailable) {
        return 'Press R/B/L/Q.'
    }
    return 'Keys unavailable - run .\scripts\restart-dev.ps1 from another shell.'
}

function Write-SupervisorBanner {
    Write-Host ''
    Write-Host '=== Dev supervisor (SIM-363 / SIM-417) ===' -ForegroundColor Cyan
    Write-Host '  App:     http://127.0.0.1:5173'
    Write-Host '  API:     http://127.0.0.1:8000'
    Write-Host '  API docs http://127.0.0.1:8000/docs'
    Write-Host ''
    if ($script:KeysAvailable) {
        Write-Host '  Keys:  [R] Restart both   [B] Backend only   [L] Logs   [Q] Quit'
        Write-Host '  Cold restart from another terminal: .\scripts\restart-dev.ps1'
        if (Test-IdeIntegratedTerminal) {
            Write-Host '  Note: Cursor/VS Code may mute keys - if R/B do nothing, use restart-dev.ps1' -ForegroundColor DarkYellow
        }
    } else {
        Write-KeysUnavailableHint
        $script:KeysUnavailableWarned = $true
    }
    if ($NoHealthRestart) {
        Write-Host '  Health watch: OFF (-NoHealthRestart) - probes shown, no auto-restart'
    } else {
        Write-Host "  Health watch: ON (fail x$HealthFailThreshold, grace ${HealthGraceSec}s / boot-wait ${BootWaitSec}s, cap $HealthRestartCap/service)"
    }
    if ($script:UseAutoRestart) {
        Write-Host '  AutoRestart: ON (job-exit; shares cap with health watch) - opt out: -NoAutoRestart'
    } else {
        Write-Host '  AutoRestart: OFF (-NoAutoRestart); health watch still ON unless -NoHealthRestart'
    }
    if ($script:UseReload) {
        Write-Host '  uvicorn --reload: ON (-Reload) — less stable on Windows mid-boot'
    } else {
        Write-Host '  uvicorn --reload: OFF (default; pass -Reload to enable)'
    }
    $beProbe = Format-ProbeStatus -Ok $script:LastBackendProbeOk
    $feProbe = Format-ProbeStatus -Ok $script:LastFrontendProbeOk
    Write-Host "  Last probe: backend=$beProbe  frontend=$feProbe  | auto-restarts used: be=$($script:BackendRestartsUsed)/$HealthRestartCap  fe=$($script:FrontendRestartsUsed)/$HealthRestartCap"
    Write-Host "  Crash log: $($script:CrashLogPath)"
    Write-Host ''
}

function Test-UrlReady {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [int]$TimeoutSec = 3,
        [switch]$CaptureHealthBody
    )
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec
        $ok = $response.StatusCode -eq 200
        if ($ok -and $CaptureHealthBody) {
            $script:LastHealthPayloadText = [string]$response.Content
            $script:LastHealthPayloadAt = Get-Date
        }
        return $ok
    } catch {
        return $false
    }
}

function Get-RingCauseHint {
    param([string[]]$Lines)
    $text = ($Lines -join "`n")
    if ($text -match 'Timed out waiting for database schema migration') {
        return 'schema-lock-timeout (boot/init_db) — tracked by SIM-461; not a mid-sim engine fault'
    }
    if ($text -match 'Application startup failed') {
        return 'application-startup-failed (lifespan/bootstrap exited process)'
    }
    if ($text -match 'Address already in use|error while attempting to bind') {
        return 'port-bind-conflict (:8000 already taken)'
    }
    if ($text -match 'Killed process|TerminateProcess|Access is denied') {
        return 'external-process-kill'
    }
    if ($text -match 'MemoryError|Cannot allocate') {
        return 'out-of-memory'
    }
    if ($text -match 'database is locked') {
        return 'sqlite-database-locked (contention; check bulk worker vs API)'
    }
    return $null
}

function Get-LastActivityLines {
    $lines = New-Object System.Collections.Generic.List[string]
    $beJob = Get-Job -Name 'full-count-backend' -ErrorAction SilentlyContinue
    $feJob = Get-Job -Name 'full-count-frontend' -ErrorAction SilentlyContinue
    $beState = if ($beJob) { $beJob.State } else { '(none)' }
    $feState = if ($feJob) { $feJob.State } else { '(none)' }
    [void]$lines.Add("Supervisor jobs: backend=$beState  frontend=$feState")
    [void]$lines.Add("Health fails: backend=$($script:BackendHealthFails) frontend=$($script:FrontendHealthFails) everOk be=$($script:BackendEverOk) fe=$($script:FrontendEverOk)")
    [void]$lines.Add("uvicorn --reload: $($script:UseReload)")

    if ($script:LastHealthPayloadText) {
        $when = if ($script:LastHealthPayloadAt) { $script:LastHealthPayloadAt.ToString('yyyy-MM-dd HH:mm:ss') } else { '?' }
        [void]$lines.Add("Last successful /api/health body (at $when):")
        [void]$lines.Add($script:LastHealthPayloadText)
    } else {
        [void]$lines.Add('Last successful /api/health body: (none yet this session)')
    }

    if (Test-Path $script:ActivityLogPath) {
        try {
            $disk = Get-Content -Path $script:ActivityLogPath -Raw -ErrorAction Stop
            [void]$lines.Add('Durable logs/dev-last-activity.json:')
            [void]$lines.Add($disk.TrimEnd())
        } catch {
            [void]$lines.Add('Durable logs/dev-last-activity.json: (unreadable)')
        }
    } else {
        [void]$lines.Add('Durable logs/dev-last-activity.json: (missing)')
    }
    return @($lines)
}

function Stop-ListenersOnPort {
    param([int]$Port)
    # Match 127.0.0.1, 0.0.0.0, and [::]:Port LISTENING rows (Vite/uvicorn bind variants).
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

function Stop-OotpJobs {
    Get-Job -Name 'ootp-*' -ErrorAction SilentlyContinue | Stop-Job -PassThru -ErrorAction SilentlyContinue | Remove-Job -Force -ErrorAction SilentlyContinue
}

function Drain-JobOutput {
    param(
        [Parameter(Mandatory = $true)][string]$JobName,
        [Parameter(Mandatory = $true)][System.Collections.Generic.Queue[string]]$Ring,
        [switch]$Keep
    )
    $job = Get-Job -Name $JobName -ErrorAction SilentlyContinue
    if (-not $job) {
        return @()
    }
    $raw = @()
    try {
        if ($Keep) {
            $raw = @(Receive-Job -Job $job -Keep -ErrorAction SilentlyContinue 2>&1)
        } else {
            $raw = @(Receive-Job -Job $job -ErrorAction SilentlyContinue 2>&1)
        }
    } catch {
        $raw = @()
    }
    $lines = @()
    foreach ($item in $raw) {
        $text = if ($null -eq $item) { '' } else { "$item" }
        foreach ($line in ($text -split "`r?`n")) {
            if ($line) {
                Add-RingLine -Ring $Ring -Line $line
                $lines += $line
            }
        }
    }
    return $lines
}

function Write-CrashLog {
    param(
        [Parameter(Mandatory = $true)][string]$Which,
        [string]$Reason = 'unexpected exit'
    )
    if (-not (Test-Path $script:LogDir)) {
        New-Item -ItemType Directory -Path $script:LogDir | Out-Null
    }
    # Drain once more so schema-lock / traceback tails land in the ring.
    [void](Drain-JobOutput -JobName 'full-count-backend' -Ring $script:BackendRing)
    [void](Drain-JobOutput -JobName 'full-count-frontend' -Ring $script:FrontendRing)

    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    $backendLines = @($script:BackendRing.ToArray())
    $frontendLines = @($script:FrontendRing.ToArray())
    # SIM-461: promote schema-lock signatures to an explicit Reason before class labels.
    $lockClass = Get-BackendCrashClass
    if ($lockClass -and ($Which -eq 'backend' -or $Which -eq 'both')) {
        $Reason = $lockClass
    }
    $isHealthProbe = ($Reason -eq 'health-probe-failed')
    $classLabel = if ($isHealthProbe) { 'health-probe' } else { 'process-level' }
    $classHint = if ($Reason -eq 'schema-lock-timeout') {
        'schema-lock-timeout (init_db waited on *.schema.lock). restart-dev / R / B force-clears locks; do not loop without Clear-SchemaLocks. Tracked by SIM-461.'
    } elseif ($isHealthProbe) {
        'health-probe (HTTP hung/wedged while job may still be Running). Confirm vs sim-worker / UI in UAT.'
    } else {
        'process-level (supervisor job exit). Confirm vs sim-worker / UI in UAT.'
    }
    $causeHint = Get-RingCauseHint -Lines $backendLines
    if (-not $causeHint) {
        $causeHint = Get-RingCauseHint -Lines $frontendLines
    }
    if ($Reason -eq 'schema-lock-timeout') {
        $causeHint = 'schema-lock-timeout (boot/init_db) — tracked by SIM-461; not a mid-sim engine fault'
    } elseif (-not $causeHint) {
        $causeHint = if ($isHealthProbe) {
            'unknown hung-health (no matching stderr signature)'
        } else {
            'unknown process-exit (no matching stderr signature)'
        }
    }
    $activityLines = @(Get-LastActivityLines)

    $body = @(
        "=== Dev crash / exit capture ($stamp) ==="
        "Which: $Which"
        "Reason: $Reason"
        "Class: $classLabel"
        "Class hint: $classHint"
        "Cause hint: $causeHint"
        ''
        '--- last activity / worker context ---'
    ) + $(if ($activityLines.Count) { $activityLines } else { @('(none)') }) + @(
        ''
        '--- full-count-backend (last lines) ---'
    ) + $(if ($backendLines.Count) { $backendLines } else { @('(empty)') }) + @(
        ''
        '--- full-count-frontend (last lines) ---'
    ) + $(if ($frontendLines.Count) { $frontendLines } else { @('(empty)') }) + @('')

    Set-Content -Path $script:CrashLogPath -Value ($body -join [Environment]::NewLine) -Encoding UTF8
    Write-Host ''
    Write-Host "Crash snippet written to $($script:CrashLogPath)" -ForegroundColor Yellow
    Write-Host "Class: $classLabel | Cause: $causeHint" -ForegroundColor Yellow
    if ($Reason -eq 'schema-lock-timeout') {
        Write-Host 'Classified: schema-lock-timeout — clearing locks before any auto-restart.' -ForegroundColor Yellow
    }
    Write-Host "--- last $Which lines ---" -ForegroundColor Yellow
    $tail = if ($Which -eq 'frontend') { $frontendLines } else { $backendLines }
    if (-not $tail.Count) {
        Write-Host '(no captured output)'
    } else {
        $tail | Select-Object -Last 20 | ForEach-Object { Write-Host $_ }
    }
    Write-Host '---------------------------' -ForegroundColor Yellow
}

function Start-BackendJob {
    $useReload = [bool]$script:UseReload
    if ($useReload) {
        Write-Host 'Starting backend (uvicorn --reload) on http://127.0.0.1:8000 ...'
    } else {
        Write-Host 'Starting backend (uvicorn, no --reload) on http://127.0.0.1:8000 ...'
    }
    Start-Job -Name 'full-count-backend' -ScriptBlock {
        param($Root, $Python, $UseReload)
        Set-Location $Root
        if ($UseReload) {
            & $Python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000 2>&1
        } else {
            & $Python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 2>&1
        }
    } -ArgumentList $Root, $python, $useReload | Out-Null
}

function Start-FrontendJob {
    Write-Host 'Starting frontend (Vite) on http://127.0.0.1:5173 ...'
    Start-Job -Name 'full-count-frontend' -ScriptBlock {
        param($Root)
        Set-Location (Join-Path $Root 'frontend')
        npm run dev -- --host 127.0.0.1 --port 5173 2>&1
    } -ArgumentList $Root | Out-Null
}

function Restart-Both {
    Write-Host 'Restarting backend + frontend...' -ForegroundColor Cyan
    $script:SuppressCrashPrompt = $true
    Wait-RestartBackoff
    Stop-OotpJobs
    Stop-ProjectPythonServers
    Stop-ListenersOnPort -Port 8000
    Stop-ListenersOnPort -Port 5173
    [void](Wait-PortFree -Port 8000 -TimeoutSec 15)
    [void](Wait-PortFree -Port 5173 -TimeoutSec 10)
    Clear-SchemaLocks
    Start-Sleep -Milliseconds 300
    $script:BackendRing.Clear()
    $script:FrontendRing.Clear()
    Start-BackendJob
    Start-FrontendJob
    Start-Sleep -Seconds 2
    Set-BootGrace
    $script:SuppressCrashPrompt = $false
    Write-Host ("Restart complete. " + (Get-KeyOrRestartHint)) -ForegroundColor Green
}

function Restart-BackendOnly {
    Write-Host 'Restarting backend only...' -ForegroundColor Cyan
    $script:SuppressCrashPrompt = $true
    Wait-RestartBackoff
    Get-Job -Name 'full-count-backend' -ErrorAction SilentlyContinue | Stop-Job -PassThru -ErrorAction SilentlyContinue | Remove-Job -Force -ErrorAction SilentlyContinue
    Stop-ProjectPythonServers
    Stop-ListenersOnPort -Port 8000
    [void](Wait-PortFree -Port 8000 -TimeoutSec 15)
    Clear-SchemaLocks
    Start-Sleep -Milliseconds 300
    $script:BackendRing.Clear()
    Start-BackendJob
    Start-Sleep -Seconds 2
    Set-BootGrace -Which 'backend'
    $script:SuppressCrashPrompt = $false
    Write-Host ("Backend restart complete. " + (Get-KeyOrRestartHint)) -ForegroundColor Green
}

function Restart-FrontendOnly {
    Write-Host 'Restarting frontend only...' -ForegroundColor Cyan
    $script:SuppressCrashPrompt = $true
    Wait-RestartBackoff
    Get-Job -Name 'full-count-frontend' -ErrorAction SilentlyContinue | Stop-Job -PassThru -ErrorAction SilentlyContinue | Remove-Job -Force -ErrorAction SilentlyContinue
    Stop-ListenersOnPort -Port 5173
    Start-Sleep -Milliseconds 600
    $script:FrontendRing.Clear()
    Start-FrontendJob
    Start-Sleep -Seconds 2
    Set-BootGrace -Which 'frontend'
    $script:SuppressCrashPrompt = $false
    Write-Host ("Frontend restart complete. " + (Get-KeyOrRestartHint)) -ForegroundColor Green
}

function Show-RecentLogs {
    Write-Host ''
    Write-Host '=== Recent logs (ring buffer + job drain) ===' -ForegroundColor Cyan
    [void](Drain-JobOutput -JobName 'full-count-backend' -Ring $script:BackendRing)
    [void](Drain-JobOutput -JobName 'full-count-frontend' -Ring $script:FrontendRing)
    Write-Host '--- backend ---'
    $backend = @($script:BackendRing.ToArray())
    if ($backend.Count) { $backend | Select-Object -Last 40 | ForEach-Object { Write-Host $_ } } else { Write-Host '(empty)' }
    Write-Host '--- frontend ---'
    $frontend = @($script:FrontendRing.ToArray())
    if ($frontend.Count) { $frontend | Select-Object -Last 40 | ForEach-Object { Write-Host $_ } } else { Write-Host '(empty)' }
    $beProbe = Format-ProbeStatus -Ok $script:LastBackendProbeOk
    $feProbe = Format-ProbeStatus -Ok $script:LastFrontendProbeOk
    Write-Host "--- health probe: backend=$beProbe  frontend=$feProbe  fails be=$($script:BackendHealthFails) fe=$($script:FrontendHealthFails) ---"
    Write-Host '============================================'
}

function Try-AutoRestartService {
    param(
        [Parameter(Mandatory = $true)][ValidateSet('backend', 'frontend', 'both')][string]$Which,
        [Parameter(Mandatory = $true)][string]$Reason
    )
    $needBackend = ($Which -eq 'backend' -or $Which -eq 'both')
    $needFrontend = ($Which -eq 'frontend' -or $Which -eq 'both')

    if ($needBackend -and $script:BackendRestartsUsed -ge $HealthRestartCap) {
        if ($script:KeysAvailable) {
            Write-Host "Auto-restart cap reached for backend ($HealthRestartCap). Press [R] restart both, [B] backend only, [L] logs, [Q] quit." -ForegroundColor Red
        } else {
            Write-Host "Auto-restart cap reached for backend ($HealthRestartCap). Keys unavailable - run .\scripts\restart-dev.ps1 from another shell." -ForegroundColor Red
        }
        return $false
    }
    if ($needFrontend -and $script:FrontendRestartsUsed -ge $HealthRestartCap) {
        if ($script:KeysAvailable) {
            Write-Host "Auto-restart cap reached for frontend ($HealthRestartCap). Press [R] restart both, [L] logs, [Q] quit." -ForegroundColor Red
        } else {
            Write-Host "Auto-restart cap reached for frontend ($HealthRestartCap). Keys unavailable - run .\scripts\restart-dev.ps1 from another shell." -ForegroundColor Red
        }
        return $false
    }

    if ($Which -eq 'both') {
        $script:BackendRestartsUsed++
        $script:FrontendRestartsUsed++
        Write-Host "Health/auto: restarting backend + frontend ($Reason)..." -ForegroundColor Yellow
        Restart-Both
        return $true
    }
    if ($Which -eq 'backend') {
        $script:BackendRestartsUsed++
        Write-Host "Health/auto: restarting backend ($Reason)..." -ForegroundColor Yellow
        Restart-BackendOnly
        return $true
    }
    $script:FrontendRestartsUsed++
    Write-Host "Health/auto: restarting frontend ($Reason)..." -ForegroundColor Yellow
    Restart-FrontendOnly
    return $true
}

function Invoke-HealthWatch {
    if ($script:SuppressCrashPrompt) {
        return
    }
    $now = Get-Date
    if ($now -lt $script:GraceUntil) {
        return
    }
    if ($script:LastHealthProbeAt -and ($now - $script:LastHealthProbeAt).TotalSeconds -lt $HealthProbeSec) {
        return
    }
    $script:LastHealthProbeAt = $now

    $backendJob = Get-Job -Name 'full-count-backend' -ErrorAction SilentlyContinue
    $frontendJob = Get-Job -Name 'full-count-frontend' -ErrorAction SilentlyContinue
    $backendRunning = $backendJob -and $backendJob.State -eq 'Running'
    $frontendRunning = $frontendJob -and $frontendJob.State -eq 'Running'

    # Only probe services whose jobs look alive - job-exit path handles dead jobs.
    if ($backendRunning) {
        $backendOk = Test-UrlReady -Url $script:HealthUrl -TimeoutSec 3 -CaptureHealthBody
        $script:LastBackendProbeOk = $backendOk
        if ($backendOk) {
            $script:BackendHealthFails = 0
            $script:BackendEverOk = $true
        } else {
            # Still booting (never healthy, under BootWaitSec): do not count toward kill/restart.
            $stillStarting = (-not $script:BackendEverOk) -and ($now -lt $script:BootDeadline)
            if ($stillStarting) {
                Write-Host 'Health probe: backend starting (waiting for /api/health)...' -ForegroundColor DarkGray
            } else {
                $script:BackendHealthFails++
                $hint = ''
                if ($script:LastHealthPayloadText -match '"worker_hint"\s*:\s*"([^"]*)"') {
                    $hint = " last_worker=$($Matches[1])"
                }
                # Mid-sim load can briefly starve a 3s probe; require extra fails when
                # the last healthy snapshot showed interactive or bulk work in flight.
                $busyGrace = $false
                if (
                    $script:LastHealthPayloadAt -and
                    ((Get-Date) - $script:LastHealthPayloadAt).TotalSeconds -lt 45 -and
                    (
                        $script:LastHealthPayloadText -match '"busy"\s*:\s*true' -or
                        $script:LastHealthPayloadText -match '"status"\s*:\s*"(queued|running)"'
                    )
                ) {
                    $busyGrace = $true
                }
                $effectiveThreshold = if ($busyGrace) { $HealthFailThreshold + 2 } else { $HealthFailThreshold }
                Write-Host "Health probe: backend FAIL ($($script:BackendHealthFails)/$effectiveThreshold)$hint$(if ($busyGrace) { ' [sim-busy grace]' })" -ForegroundColor DarkYellow
                # Stash effective threshold for trip check below via script var.
                $script:BackendHealthTripAt = $effectiveThreshold
            }
        }
    }
    if (-not $backendRunning -or $script:BackendHealthFails -eq 0) {
        $script:BackendHealthTripAt = $HealthFailThreshold
    }
    if ($frontendRunning) {
        $frontendOk = Test-UrlReady -Url $script:FrontendUrl -TimeoutSec 3
        $script:LastFrontendProbeOk = $frontendOk
        if ($frontendOk) {
            $script:FrontendHealthFails = 0
            $script:FrontendEverOk = $true
        } else {
            $stillStarting = (-not $script:FrontendEverOk) -and ($now -lt $script:BootDeadline)
            if ($stillStarting) {
                Write-Host 'Health probe: frontend starting (waiting for Vite)...' -ForegroundColor DarkGray
            } else {
                $script:FrontendHealthFails++
                Write-Host "Health probe: frontend FAIL ($($script:FrontendHealthFails)/$HealthFailThreshold)" -ForegroundColor DarkYellow
            }
        }
    }

    if ($NoHealthRestart) {
        return
    }

    $beTripNeed = if ($script:BackendHealthTripAt) { [int]$script:BackendHealthTripAt } else { $HealthFailThreshold }
    $backendTrip = $backendRunning -and ($script:BackendHealthFails -ge $beTripNeed)
    $frontendTrip = $frontendRunning -and ($script:FrontendHealthFails -ge $HealthFailThreshold)
    if (-not $backendTrip -and -not $frontendTrip) {
        return
    }

    if ($backendTrip -and $frontendTrip) {
        Write-CrashLog -Which 'both' -Reason 'health-probe-failed'
        [void](Try-AutoRestartService -Which 'both' -Reason 'health-probe-failed')
        return
    }
    if ($backendTrip) {
        Write-CrashLog -Which 'backend' -Reason 'health-probe-failed'
        [void](Try-AutoRestartService -Which 'backend' -Reason 'health-probe-failed')
        return
    }
    Write-CrashLog -Which 'frontend' -Reason 'health-probe-failed'
    [void](Try-AutoRestartService -Which 'frontend' -Reason 'health-probe-failed')
}

if ($ProbeKeysOnly) {
    $script:KeysAvailable = Test-ConsoleKeyInputAvailable
    $ide = Test-IdeIntegratedTerminal
    Write-Host "KeysAvailable=$($script:KeysAvailable) IdeIntegrated=$ide IsInputRedirected=$([Console]::IsInputRedirected) UserInteractive=$([Environment]::UserInteractive)"
    if ($script:KeysAvailable) {
        Write-Host '  Keys:  [R] Restart both   [B] Backend only   [L] Logs   [Q] Quit'
        if ($ide) {
            Write-Host '  Note: Cursor/VS Code may mute keys - if R/B do nothing, use restart-dev.ps1' -ForegroundColor DarkYellow
        }
    } else {
        Write-KeysUnavailableHint
    }
    exit 0
}

$python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    Write-Error "Missing venv at $python. Run: python -m venv .venv then pip install -r requirements.txt"
}

Stop-OotpJobs
Stop-ProjectPythonServers
Stop-ListenersOnPort -Port 8000
Stop-ListenersOnPort -Port 5173
[void](Wait-PortFree -Port 8000 -TimeoutSec 15)
[void](Wait-PortFree -Port 5173 -TimeoutSec 10)
Clear-SchemaLocks
Start-Sleep -Milliseconds 300

if (-not $SkipFrontendBuild.IsPresent) {
    Write-Host 'Building frontend (also served at http://127.0.0.1:8000) ...'
    Push-Location (Join-Path $Root 'frontend')
    npm run build
    Pop-Location
}

Start-BackendJob
Start-FrontendJob
Start-Sleep -Seconds 3
Set-BootGrace
$script:KeysAvailable = Test-ConsoleKeyInputAvailable
Write-SupervisorBanner

$running = $true
while ($running) {
    [void](Drain-JobOutput -JobName 'full-count-backend' -Ring $script:BackendRing)
    [void](Drain-JobOutput -JobName 'full-count-frontend' -Ring $script:FrontendRing)

    $backendJob = Get-Job -Name 'full-count-backend' -ErrorAction SilentlyContinue
    $frontendJob = Get-Job -Name 'full-count-frontend' -ErrorAction SilentlyContinue

    if (-not $script:SuppressCrashPrompt) {
        if ($backendJob -and $backendJob.State -ne 'Running') {
            Write-CrashLog -Which 'backend' -Reason "job state=$($backendJob.State)"
            Remove-Job -Job $backendJob -Force -ErrorAction SilentlyContinue
            $didAuto = $false
            if ($script:UseAutoRestart) {
                $didAuto = Try-AutoRestartService -Which 'backend' -Reason "job state exit"
            }
            if (-not $didAuto) {
                Write-StoppedPrompt -Which 'backend'
            }
        }

        if ($frontendJob -and $frontendJob.State -ne 'Running') {
            Write-CrashLog -Which 'frontend' -Reason "job state=$($frontendJob.State)"
            Remove-Job -Job $frontendJob -Force -ErrorAction SilentlyContinue
            $didAuto = $false
            if ($script:UseAutoRestart) {
                $didAuto = Try-AutoRestartService -Which 'frontend' -Reason "job state exit"
            }
            if (-not $didAuto) {
                Write-StoppedPrompt -Which 'frontend'
            }
        }

        Invoke-HealthWatch
    }

    if ($script:KeysAvailable) {
        while ($true) {
            $char = Read-SupervisorKeyChar
            if ($null -eq $char) {
                break
            }
            switch -Regex ($char) {
                '^[Rr]$' {
                    Restart-Both
                }
                '^[Bb]$' {
                    Restart-BackendOnly
                }
                '^[Ll]$' {
                    Show-RecentLogs
                }
                '^[Qq]$' {
                    Write-Host 'Stopping jobs...' -ForegroundColor Cyan
                    $running = $false
                }
            }
            if (-not $running) {
                break
            }
        }
        if (-not $script:KeysAvailable -and -not $script:KeysUnavailableWarned) {
            Write-KeysUnavailableHint
            $script:KeysUnavailableWarned = $true
        }
    }

    if ($running) {
        Start-Sleep -Milliseconds 500
    }
}

Stop-OotpJobs
Stop-ProjectPythonServers
Stop-ListenersOnPort -Port 8000
Stop-ListenersOnPort -Port 5173
Write-Host 'Dev supervisor stopped.' -ForegroundColor Cyan
