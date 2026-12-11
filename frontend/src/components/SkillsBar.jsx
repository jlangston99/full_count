/*
 * FILE GUIDE — SkillsBar.jsx
 * What this is: Horizontal 20–80 scouting bars for current tools.
 * What the user sees: Green current fill, lighter green potential, 20 at the left and 80 at the right.
 * API endpoints: None
 */
// --- Section: Imports ---
import { skillLabel } from '../lib/format.js'
import { potentialForTool, scoutBarPct } from '../lib/scoutScale.js'


// --- Section: Constants ---
const DEFAULT_SKILLS = [
  'overall',
  'contact',
  'power',
  'eye',
  'speed',
  'defense',
  'velocity',
  'control',
  'stuff',
  'stamina',
]

/**
 * React component: Skills Bar.
 */
function SkillsBar({ skills, potentials, overallPotential, keys = DEFAULT_SKILLS, compact = false }) {
  if (!skills) {
    return <p className="text-sm text-ink-faint">No scouting grades available.</p>
  }

  const rows = keys
    .filter((key) => skills[key] !== null && skills[key] !== undefined)
    .map((key) => {
      const value = Number(skills[key])
      const potential = potentialForTool(key, potentials, overallPotential)
      return {
        key,
        value,
        potential,
        currentPct: scoutBarPct(value),
        potentialPct: potential == null ? null : scoutBarPct(potential),
      }
    })
    .filter((row) => !Number.isNaN(row.value))

  return (
    <div className={compact ? 'space-y-2' : 'space-y-3'}>
      {rows.map((row) => (
        <div key={row.key} className="grid grid-cols-[88px_1fr_56px] items-center gap-3">
          <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-muted">
            {skillLabel(row.key)}
          </p>
          <div>
            <div
              className={`relative overflow-hidden rounded-full bg-paper-deep ${compact ? 'h-2' : 'h-2.5'}`}
              role="img"
              aria-label={`${skillLabel(row.key)} ${row.value} of 20 to 80${row.potential != null ? `, potential ${row.potential}` : ''}`}
            >
              {row.potentialPct != null ? (
                <div
                  className="absolute inset-y-0 left-0 rounded-full bg-success/35"
                  style={{ width: `${row.potentialPct}%` }}
                />
              ) : null}
              <div
                className="absolute inset-y-0 left-0 rounded-full bg-success"
                style={{ width: `${row.currentPct}%` }}
              />
            </div>
            <div className="mt-0.5 flex justify-between text-[10px] tabular-nums text-ink-faint">
              <span>20</span>
              <span>80</span>
            </div>
          </div>
          <p className="text-right text-xs font-semibold tabular-nums text-ink">
            {row.potential != null && row.potential !== row.value
              ? `${row.value} / ${row.potential}`
              : row.value}
          </p>
        </div>
      ))}
    </div>
  )
}

export default SkillsBar
