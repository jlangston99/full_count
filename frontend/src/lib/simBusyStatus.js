/**
 * Shared helpers for “simulation in progress” status from /api/sim/jobs/active.
 */

/**
 * True when the server reports an interactive advance lock or active bulk job.
 */
export function isServerSimBusy(payload) {
  if (!payload || typeof payload !== 'object') {
    return false
  }
  if (payload.sim_busy === true) {
    return true
  }
  if (payload.interactive?.busy) {
    return true
  }
  const status = payload.job?.status
  return status === 'queued' || status === 'running'
}

/**
 * Map `/api/sim/jobs/active` into shell busy state.
 * Call on mount / remount and after save-reload so the banner does not depend on
 * React-only flags left over from a previous session.
 */
export function hydrateSimBusyFromActivePayload(payload) {
  const interactive = payload?.interactive?.busy ? payload.interactive : null
  const job = payload?.job && (payload.job.status === 'queued' || payload.job.status === 'running')
    ? payload.job
    : null
  const serverBusy = isServerSimBusy(payload)
  return {
    interactiveAdvance: interactive,
    activeJob: job,
    serverBusy,
    message: formatSimInProgressMessage({
      interactive,
      job,
      clientLoading: false,
    }),
  }
}

/**
 * Format elapsed milliseconds as a short human string (e.g. "12s", "2m 05s").
 */
export function formatSimElapsed(elapsedMs) {
  if (elapsedMs == null || elapsedMs === '') {
    return null
  }
  const ms = Number(elapsedMs)
  if (!Number.isFinite(ms) || ms < 0) {
    return null
  }
  const totalSeconds = Math.floor(ms / 1000)
  if (totalSeconds < 60) {
    return `${totalSeconds}s`
  }
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  if (minutes < 60) {
    return `${minutes}m ${String(seconds).padStart(2, '0')}s`
  }
  const hours = Math.floor(minutes / 60)
  const remMinutes = minutes % 60
  return `${hours}h ${String(remMinutes).padStart(2, '0')}m`
}

/**
 * Friendly label for the interactive advance lock.
 */
export function interactiveAdvanceLabel(label) {
  const key = String(label || '').trim().toLowerCase()
  if (key === 'next-event' || key === 'next_event' || key === 'next-day' || key === 'next_day') {
    return 'Next event'
  }
  if (!key) {
    return 'Simulation'
  }
  return key.replace(/[_-]+/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase())
}

/**
 * One-line status for header / banner when a sim is running.
 */
export function formatSimInProgressMessage({ interactive = null, job = null, clientLoading = false } = {}) {
  if (job && (job.status === 'queued' || job.status === 'running')) {
    const progress = job.progress_message || job.status
    const counts =
      job.progress_total != null
        ? ` (${job.progress_current}/${job.progress_total})`
        : job.progress_current != null
          ? ` (${job.progress_current})`
          : ''
    return `Bulk sim in progress: ${progress}${counts}`
  }
  if (interactive?.busy) {
    const what = interactiveAdvanceLabel(interactive.label)
    const elapsed = formatSimElapsed(interactive.elapsed_ms)
    return elapsed ? `${what} in progress · ${elapsed}` : `${what} in progress`
  }
  if (clientLoading) {
    return 'Simulation in progress…'
  }
  return null
}
