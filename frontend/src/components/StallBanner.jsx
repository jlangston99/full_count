/*
 * FILE GUIDE — StallBanner.jsx
 * What this is: Explicit stalled / connection-lost banner for the app shell.
 * What the user sees: Error banner when the API is unreachable or a sim job
 *   stops heartbeating — not a silent spinner.
 * API endpoints: none (parent polls health + jobs).
 */
import { StatusBanner } from './AuthoringKit.jsx'

/**
 * Connection-lost and/or sim-heartbeat-stalled warning.
 */
function StallBanner({ connectionLost = false, jobStalled = false, onRetry = null }) {
  if (!connectionLost && !jobStalled) {
    return null
  }

  const title = connectionLost ? 'Connection lost' : 'Simulation stalled'
  const message = connectionLost
    ? 'The backend is unreachable. Press [R] in the start-dev supervisor window, or run .\\scripts\\restart-dev.ps1 from the repo root, then reload this page.'
    : 'The sim job stopped heartbeating. Cancel the job, or restart with [R] in start-dev / .\\scripts\\restart-dev.ps1 if cancel does nothing.'

  return (
    <StatusBanner tone={connectionLost ? 'error' : 'warning'} title={title} message={message}>
      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          className="border border-danger/40 px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.16em] text-danger hover:bg-danger-soft"
        >
          Retry now
        </button>
      ) : null}
    </StatusBanner>
  )
}

export default StallBanner
