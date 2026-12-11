# =============================================================================
# FILE GUIDE — review-logos.ps1 (logo dedupe reviewer launcher)
# =============================================================================
# What this script does:
#   Runs the three stages of the logo duplicate reviewer in order, skipping
#   any that are already done:
#     1. Index   — scan the OneDrive logo library, hash it, build thumbnails
#     2. Group   — sort duplicates into review queues A, B and C
#     3. Serve   — open the review app at http://127.0.0.1:8010
#
# Who runs it:
#   You, from the project root:
#     .\scripts\review-logos.ps1
#
# Useful switches:
#     .\scripts\review-logos.ps1 -Reindex     # rescan after editing files
#     .\scripts\review-logos.ps1 -Regroup     # rebuild queues only
#     .\scripts\review-logos.ps1 -Threshold 4 # stricter near-duplicate matching
#     .\scripts\review-logos.ps1 -NoServe     # index and group, then stop
#
# This never modifies your logo library. When you are ready to carry out the
# decisions you made in the app:
#     .\.venv\Scripts\python -m scripts.logo_review.apply           # dry run
#     .\.venv\Scripts\python -m scripts.logo_review.apply --apply   # do it
#
# How to stop the server:
#   Ctrl+C in this window.
# =============================================================================

param(
    [switch]$Reindex,
    [switch]$Regroup,
    [switch]$NoServe,
    [int]$Threshold = 6
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    Write-Error "Missing venv at $python. Run: python -m venv .venv then pip install -r requirements.txt"
}

$dataDir = Join-Path $Root '.logo_review'
$dbPath = Join-Path $dataDir 'logo_review.sqlite3'

function Stop-ListenersOnPort {
    param([int]$Port)
    $lines = netstat -ano | Select-String "127\.0\.0\.1:$Port\s+.*LISTENING"
    foreach ($line in $lines) {
        if ($line -match '\s+(\d+)\s*$') {
            Stop-Process -Id ([int]$Matches[1]) -Force -ErrorAction SilentlyContinue
        }
    }
}

# --- stage 1: index -------------------------------------------------------
if ($Reindex -or -not (Test-Path $dbPath)) {
    Write-Host ''
    Write-Host '=== Indexing logo library (first run takes a few minutes) ===' -ForegroundColor Cyan
    & $python -m scripts.logo_review.index
    if ($LASTEXITCODE -ne 0) { Write-Error 'Indexing failed.' }
    $Regroup = $true
} else {
    Write-Host 'Index found. Use -Reindex to rescan after changing files.' -ForegroundColor DarkGray
}

# --- stage 2: group -------------------------------------------------------
$setCount = 0
if (Test-Path $dbPath) {
    $setCount = & $python -c "import sys; sys.path.insert(0,'.'); from scripts.logo_review import db; c=db.connect(); print(c.execute('SELECT COUNT(*) FROM sets').fetchone()[0]); c.close()"
}

if ($Regroup -or [int]$setCount -eq 0) {
    Write-Host ''
    Write-Host '=== Building review queues ===' -ForegroundColor Cyan
    & $python -m scripts.logo_review.grouping --threshold $Threshold
    if ($LASTEXITCODE -ne 0) { Write-Error 'Grouping failed.' }
} else {
    Write-Host "Review queues ready ($setCount sets). Use -Regroup to rebuild." -ForegroundColor DarkGray
}

if ($NoServe) {
    Write-Host ''
    Write-Host 'Done. Start the reviewer with: .\scripts\review-logos.ps1' -ForegroundColor Green
    return
}

# --- stage 3: serve -------------------------------------------------------
Stop-ListenersOnPort -Port 8010

Write-Host ''
Write-Host '=== Logo reviewer ===' -ForegroundColor Cyan
Write-Host '  Open:  http://127.0.0.1:8010'
Write-Host '  Keys:  J/K move, 1-9 toggle delete, A accept, Enter reviewed, R rename, U undo'
Write-Host '  Stop:  Ctrl+C'
Write-Host ''
Write-Host '  Nothing is changed on disk until you run:' -ForegroundColor Yellow
Write-Host '    .\.venv\Scripts\python -m scripts.logo_review.apply' -ForegroundColor Yellow
Write-Host ''

Start-Process 'http://127.0.0.1:8010'
& $python -m scripts.logo_review.server
