/*
 * FILE GUIDE — SimInProgressBanner.jsx
 * What this is: Persistent “simulation in progress” banner for the app shell.
 * What the user sees: Hard-to-miss notice while next-event or bulk sim is locked.
 * API endpoints: none (parent polls /api/sim/jobs/active).
 */
import { StatusBanner } from './AuthoringKit.jsx'

/**
 * Always-visible sim lock banner (dark-mode token tones via StatusBanner).
 */
function SimInProgressBanner({ message = null, onCancel = null, cancelLabel = 'Cancel job' }) {
  if (!message) {
    return null
  }

  return (
    <StatusBanner
      tone="info"
      title="Simulation in progress"
      message={`${message} Advance and bulk sim stay locked until this finishes.`}
    >
      {onCancel ? (
        <button
          type="button"
          onClick={onCancel}
          className="border border-rule px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.16em] text-ink-muted hover:border-danger/40 hover:bg-danger-soft hover:text-danger"
        >
          {cancelLabel}
        </button>
      ) : null}
    </StatusBanner>
  )
}

export default SimInProgressBanner
