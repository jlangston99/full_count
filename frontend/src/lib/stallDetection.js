/*
 * FILE GUIDE — stallDetection.js
 * What this is: Pure helpers for connection-lost and sim-heartbeat stall UX.
 * What the user sees: Feeds banners that replace a silent forever-spinner.
 * API endpoints: none (client-side only; callers poll /api/health and job payloads).
 */

/** UI warning when a queued/running job's heartbeat is this old (ms). */
export const JOB_HEARTBEAT_STALL_MS = 90_000

/** Consecutive failed health checks before showing connection-lost. */
export const CONNECTION_FAIL_THRESHOLD = 2

/**
 * Parse an ISO timestamp from a job payload into epoch ms, or null.
 */
export function parseJobTimestampMs(value) {
  if (!value || typeof value !== 'string') {
    return null
  }
  const ms = Date.parse(value)
  return Number.isFinite(ms) ? ms : null
}

/**
 * Best-available heartbeat moment for a simulation job payload.
 */
export function jobHeartbeatMs(job) {
  if (!job || typeof job !== 'object') {
    return null
  }
  return (
    parseJobTimestampMs(job.heartbeat_at) ??
    parseJobTimestampMs(job.started_at) ??
    parseJobTimestampMs(job.created_at)
  )
}

/**
 * True when a queued/running job has gone silent past the stall threshold.
 */
export function isJobHeartbeatStalled(job, nowMs = Date.now(), stallMs = JOB_HEARTBEAT_STALL_MS) {
  if (!job || (job.status !== 'queued' && job.status !== 'running')) {
    return false
  }
  const heartbeatMs = jobHeartbeatMs(job)
  if (heartbeatMs == null) {
    return false
  }
  return nowMs - heartbeatMs > stallMs
}

/**
 * Advance a consecutive-failure counter after a health probe.
 * Returns the next failure count and whether the UI should show connection lost.
 */
export function nextConnectionFailureState(previousFailures, probeOk, threshold = CONNECTION_FAIL_THRESHOLD) {
  const failures = probeOk ? 0 : Math.max(0, Number(previousFailures) || 0) + 1
  return {
    failures,
    connectionLost: failures >= threshold,
  }
}
