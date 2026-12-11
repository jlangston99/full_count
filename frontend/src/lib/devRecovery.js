/*
 * FILE GUIDE — devRecovery.js
 * What this is: Shared copy + helpers for backend-down recovery UX (SIM-363).
 * What the user sees: Restart hint text in the SPA when the API is unreachable.
 * API endpoints: Used with GET /api/health polling.
 */

/** PowerShell command shown when the API is down (cold restart or in-supervisor R). */
export const DEV_RESTART_HINT =
  '.\\scripts\\restart-dev.ps1   (or press R in an already-running start-dev.ps1 window)'

/** Path written by the supervisor on unexpected job exit. */
export const DEV_CRASH_LOG_PATH = 'logs/dev-last-crash.txt'

/**
 * Whether an error looks like a dead/unreachable backend (not a normal 4xx).
 */
export function isBackendUnreachableError(error) {
  if (!error) {
    return false
  }
  const status = error.status
  if (status === 0 || status === undefined || status === null) {
    return true
  }
  if (typeof status === 'number' && status >= 502) {
    return true
  }
  if (error.isNonJsonResponse) {
    return true
  }
  const message = String(error.message || '').toLowerCase()
  return (
    message.includes('failed to fetch') ||
    message.includes('networkerror') ||
    message.includes('backend may be down') ||
    message.includes('aborted')
  )
}
