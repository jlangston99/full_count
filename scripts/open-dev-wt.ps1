# =============================================================================
# FILE GUIDE - open-dev-wt.ps1 (SIM-434: open Windows Terminal running the sim)
# =============================================================================
# What this script does:
#   Opens a NEW external Windows Terminal window (wt.exe) in the repo root and
#   runs scripts\start-dev.ps1 there, so the supervisor hotkeys (R/B/L/Q) work.
#   Cursor / VS Code integrated terminals often mute those keys.
#
#   It VERIFIES the launch: the new window writes a handshake file
#   (logs\dev-wt-handshake-<token>.json) before starting the sim, and this
#   script waits for it. You get an explicit "opened OK" or a failure message
#   with next steps - no more guessing whether the window appeared.
#
# What it does NOT do:
#   - It does not change start-dev.ps1 / restart-dev.ps1. Those still run fine
#     directly from Cursor, plain PowerShell, or agent/CI-style shells.
#   - It is not required.
#
# Usage (from any terminal, repo root):
#   .\scripts\open-dev-wt.ps1
#   .\scripts\open-dev-wt.ps1 -SkipFrontendBuild
#   .\scripts\open-dev-wt.ps1 -Reload -NoAutoRestart
#   .\scripts\open-dev-wt.ps1 -Restart            # runs restart-dev.ps1 instead
#   .\scripts\open-dev-wt.ps1 -Inline             # skip WT; run start-dev here
#   .\scripts\open-dev-wt.ps1 -Conhost            # external plain PowerShell window (no wt.exe)
#   .\scripts\open-dev-wt.ps1 -Force              # launch even if a supervisor already runs
#   .\scripts\open-dev-wt.ps1 -DryRun             # print the wt command, launch nothing
#   .\scripts\open-dev-wt.ps1 -ProbeKeysOnly      # safe smoke test: new window just prints key status
#
# Any other arguments are forwarded to start-dev.ps1, e.g. -HealthRestartCap 5.
#
# Exit codes: 0 launched + verified (or -DryRun/-Inline ok), 1 launch failed,
#             2 supervisor already running (use -Force or focus that window).
# =============================================================================

[CmdletBinding()]
param(
    [switch]$Restart,
    [switch]$Inline,
    [switch]$Conhost,
    [switch]$Force,
    [switch]$DryRun,
    [switch]$NoWait,
    [int]$VerifyTimeoutSec = 25,
    # Internal: set by this script when re-invoked inside the new window.
    [switch]$WtChild,
    [string]$WtToken,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ForwardArgs
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$targetName = if ($Restart) { 'restart-dev.ps1' } else { 'start-dev.ps1' }
$targetScript = Join-Path $PSScriptRoot $targetName
$logDir = Join-Path $Root 'logs'
$windowTitle = "FULL COUNT - $targetName"

$forward = @()
if ($ForwardArgs) { $forward = @($ForwardArgs) }

# Prefer PowerShell 7 (pwsh) when installed; otherwise Windows PowerShell.
$shell = Get-Command pwsh.exe -ErrorAction SilentlyContinue
if (-not $shell) { $shell = Get-Command powershell.exe -ErrorAction Stop }

# -----------------------------------------------------------------------------
# CHILD MODE: running inside the new window. Handshake, then run the target.
# -----------------------------------------------------------------------------
if ($WtChild) {
    try { $Host.UI.RawUI.WindowTitle = $windowTitle } catch { }
    Set-Location $Root
    if ($WtToken) {
        try {
            if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
            $hs = [ordered]@{
                token     = $WtToken
                pid       = $PID
                wtSession = $env:WT_SESSION
                shell     = (Get-Process -Id $PID).Path
                target    = $targetName
                cwd       = (Get-Location).Path
                at        = (Get-Date).ToString('o')
            }
            $hs | ConvertTo-Json | Set-Content -Path (Join-Path $logDir "dev-wt-handshake-$WtToken.json") -Encoding UTF8
        } catch {
            Write-Host "Handshake write failed (launch still OK): $($_.Exception.Message)" -ForegroundColor DarkYellow
        }
    }
    Write-Host "[open-dev-wt] $targetName in $Root (WT_SESSION=$(if ($env:WT_SESSION) { 'set' } else { 'not set' }))" -ForegroundColor Cyan
    # Child process keeps "-Switch" tokens as real parameters. Window stays open (-NoExit).
    & $shell.Source -ExecutionPolicy Bypass -File $targetScript @forward
    $code = $LASTEXITCODE
    Write-Host ''
    Write-Host "[open-dev-wt] $targetName exited with code $code. This window stays open; re-run: .\scripts\$targetName" -ForegroundColor Yellow
    return
}

# -----------------------------------------------------------------------------
# PARENT MODE
# -----------------------------------------------------------------------------
function Write-FailHint {
    param([string]$Why)
    Write-Host ''
    Write-Host "Could not open an external terminal: $Why" -ForegroundColor Red
    Write-Host '  Try one of:' -ForegroundColor Yellow
    Write-Host "    .\scripts\open-dev-wt.ps1 -Conhost     (plain external PowerShell window)"
    Write-Host '    Press Win+R, run powershell, then:'
    Write-Host "      cd `"$Root`""
    Write-Host "      .\scripts\$targetName $($forward -join ' ')"
    Write-Host '    Install WT: winget install --id Microsoft.WindowsTerminal'
    Write-Host ''
}

function Format-WtArg {
    param([string]$Value)
    # wt.exe treats ';' as a command separator - escape it for forwarded values.
    $v = $Value -replace ';', '\;'
    if ($v -match '[\s"]' -or $v -eq '') {
        # Double trailing backslashes so they do not escape the closing quote.
        $v = $v -replace '(\\+)$', '$1$1'
        return '"' + ($v -replace '"', '\"') + '"'
    }
    return $v
}

function Get-RunningSupervisors {
    # Other start-dev.ps1 supervisors (excluding probe-only runs and this process tree).
    try {
        Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {
            $_.ProcessId -ne $PID -and
            $_.CommandLine -and
            $_.CommandLine -match '[\\/]start-dev\.ps1' -and
            $_.CommandLine -notmatch 'ProbeKeysOnly' -and
            $_.Name -match '^(pwsh|powershell)\.exe$'
        }
    } catch {
        @()
    }
}

if (-not (Test-Path $targetScript)) {
    Write-Host "Missing $targetScript" -ForegroundColor Red
    exit 1
}

if ($Inline) {
    & $shell.Source -ExecutionPolicy Bypass -File $targetScript @forward
    exit $LASTEXITCODE
}

# Already-running supervisor? (start-dev would kill its children and fight for ports.)
$isProbe = [bool]($forward | Where-Object { $_ -match '^-?ProbeKeysOnly$' })
if (-not $Restart -and -not $Force -and -not $isProbe -and -not $DryRun) {
    $existing = @(Get-RunningSupervisors)
    if ($existing.Count -gt 0) {
        $pids = ($existing | ForEach-Object { $_.ProcessId }) -join ', '
        Write-Host "A dev supervisor (start-dev.ps1) is already running (PID $pids)." -ForegroundColor Yellow
        Write-Host '  Focus that window and press [R] to restart, or run .\scripts\restart-dev.ps1.'
        Write-Host '  To open a fresh supervisor anyway (it will take over ports 8000/5173): add -Force'
        exit 2
    }
}

$token = [guid]::NewGuid().ToString('N').Substring(0, 12)
$childArgs = @(
    '-NoExit',
    '-ExecutionPolicy', 'Bypass',
    '-File', (Format-WtArg $PSCommandPath),
    '-WtChild',
    '-WtToken', $token
)
if ($Restart) { $childArgs += '-Restart' }
$childArgs += @($forward | ForEach-Object { Format-WtArg $_ })

if ($Conhost) {
    $launcher = $shell.Source
    $launchArgs = $childArgs -join ' '
    $how = 'external PowerShell window'
} else {
    $wt = Get-Command wt.exe -ErrorAction SilentlyContinue
    if (-not $wt) {
        Write-FailHint 'wt.exe was not found on PATH.'
        exit 1
    }
    $launcher = $wt.Source
    # -w new: always a new window (never hijack an existing WT tab).
    # -d: start directory. --title/--suppressApplicationTitle: identifiable window title.
    $launchArgs = (@(
            '-w', 'new',
            '-d', (Format-WtArg $Root),
            '--title', (Format-WtArg $windowTitle),
            '--suppressApplicationTitle',
            (Format-WtArg $shell.Source)
        ) + $childArgs) -join ' '
    $how = 'Windows Terminal'
}

if ($DryRun) {
    Write-Host '[DryRun] Would run:' -ForegroundColor Cyan
    Write-Host "  $launcher $launchArgs"
    exit 0
}

Write-Host "Opening $how -> $targetName (shell: $(Split-Path -Leaf $shell.Source)) ..."
try {
    if ($Conhost) {
        Start-Process -FilePath $launcher -ArgumentList $launchArgs -WorkingDirectory $Root | Out-Null
    } else {
        Start-Process -FilePath $launcher -ArgumentList $launchArgs | Out-Null
    }
} catch {
    Write-FailHint "Start-Process failed: $($_.Exception.Message)"
    exit 1
}

if ($NoWait) {
    Write-Host 'Launched (not verifying: -NoWait).' -ForegroundColor Green
    exit 0
}

# Verify: wait for the new window's handshake file.
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$hsPath = Join-Path $logDir "dev-wt-handshake-$token.json"
$deadline = (Get-Date).AddSeconds([Math]::Max(3, $VerifyTimeoutSec))
while (-not (Test-Path $hsPath) -and (Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 300
}

if (-not (Test-Path $hsPath)) {
    Write-FailHint "no confirmation from the new window within ${VerifyTimeoutSec}s (it may be blocked, closed immediately, or waiting behind another window)."
    exit 1
}

$hs = $null
try { $hs = Get-Content $hsPath -Raw | ConvertFrom-Json } catch { }
Remove-Item $hsPath -Force -ErrorAction SilentlyContinue

# Best effort: bring the new window forward (Windows may refuse focus steal).
try {
    $null = (New-Object -ComObject WScript.Shell).AppActivate($windowTitle)
} catch { }

$detail = if ($hs) { "shell PID $($hs.pid), WT_SESSION=$(if ($hs.wtSession) { 'yes' } else { 'no' })" } else { 'confirmed' }
Write-Host "OK: $how opened and running $targetName ($detail)." -ForegroundColor Green
Write-Host "Look for the window titled '$windowTitle' (check the taskbar if it is behind Cursor). Keys R/B/L/Q work there; this shell is free." -ForegroundColor Green
exit 0
