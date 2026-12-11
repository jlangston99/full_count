/*
 * FILE GUIDE — StandingsGroupToggle.jsx
 * What this is: Toggle buttons for standings grouping mode.
 * What the user sees: By Division / League / Wildcard / Qualifiers switches.
 * API endpoints: None
 */
// --- Section: Imports ---
import { STANDINGS_GROUP_LABELS } from '../lib/standings.js'

/**
 * React component: Standings Group Toggle.
 */
function StandingsGroupToggle({ value = 'division', onChange, modes = [] }) {
  return (
    <div
      className="inline-flex flex-wrap border border-rule bg-paper-raised p-1"
      role="group"
      aria-label="Standings grouping"
    >
      {modes.map((mode) => (
        <button
          key={mode}
          type="button"
          onClick={() => onChange(mode)}
          aria-pressed={value === mode}
          className={`px-3 py-1.5 text-xs font-semibold uppercase tracking-[0.18em] transition ${
            value === mode
              ? 'bg-paper-deep text-ink'
              : 'text-ink-faint hover:text-ink'
          }`}
        >
          {STANDINGS_GROUP_LABELS[mode]}
        </button>
      ))}
    </div>
  )
}

export default StandingsGroupToggle
