/*
 * FILE GUIDE — EntrantGrid.jsx
 * What this is: Checkbox grid to pick teams or nations for a tournament.
 * What the user sees: Searchable list of entrants with select-all controls.
 * API endpoints: None; uses teams/nations from parent
 */
// --- Section: Imports ---
import { bracketStanding } from '../lib/bracketStanding.js'
import TeamMark from './TeamMark.jsx'


// --- Section: Constants ---
// Colors (SIM-427): winners green · middle yellow · losers orange · eliminated red.
// DE reuses middle (yellow) styles for its LOSERS badge — see standingStyles().
const STANDING_STYLES = {
  CHAMPION: {
    card: 'border-success/20 bg-success/10',
    badge: 'border-success/22 bg-success/8 text-success',
  },
  WINNERS: {
    card: 'border-success/20 bg-success/10',
    badge: 'border-success/22 bg-success/8 text-success',
  },
  ALIVE: {
    card: 'border-rule bg-paper-raised',
    badge: 'border-rule-strong bg-paper-deep text-ink-muted',
  },
  ADVANCED: {
    card: 'border-success/20 bg-success/10',
    badge: 'border-success/22 bg-success/8 text-success',
  },
  MIDDLE: {
    card: 'border-warning/40 bg-warning-soft',
    badge: 'border-warning/40 bg-warning-soft text-warning',
  },
  LOSERS: {
    card: 'border-caution/40 bg-caution-soft',
    badge: 'border-caution/40 bg-caution-soft text-caution',
  },
  ELIMINATED: {
    card: 'border-danger/20 bg-danger/10',
    badge: 'border-danger/22 bg-danger/8 text-danger',
  },
}

/**
 * Resolve badge/card styles. DE's single drop lane is labeled LOSERS but uses
 * middle (yellow) styling; TE LOSERS (2-loss) stays orange.
 */
function standingStyles(standing, stageFormat) {
  if (standing === 'LOSERS' && stageFormat === 'double_elim') {
    return STANDING_STYLES.MIDDLE
  }
  return STANDING_STYLES[standing] || STANDING_STYLES.WINNERS
}

/**
 * React component: Bracket Standing Badge.
 */
function BracketStandingBadge({ standing, stageFormat }) {
  const styles = standingStyles(standing, stageFormat)
  return (
    <span
      className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-[0.14em] ${styles.badge}`}
    >
      {standing}
    </span>
  )
}

/**
 * React component: Entrant Grid.
 */
function EntrantGrid({
  entries = [],
  emptyText = 'No entries.',
  stageFormat = null,
  stageStatus = null,
  preferEntrySeed = false,
}) {
  if (!entries?.length) {
    return (
      <div className="border border-dashed border-rule-strong bg-paper-deep/50 px-4 py-8 text-center text-sm text-ink-muted">
        {emptyText}
      </div>
    )
  }

  const useBracketStanding = ['single_elim', 'double_elim', 'triple_elim'].includes(stageFormat)
  const sorted = [...entries].sort((left, right) => (left.seed ?? 999) - (right.seed ?? 999))

  return (
    <div className="grid grid-cols-2 gap-2 md:grid-cols-3 lg:grid-cols-4">
      {sorted.map((entry) => {
        const standing = useBracketStanding ? bracketStanding(entry, stageFormat, stageStatus) : null
        const styles = standing ? standingStyles(standing, stageFormat) : null

        return (
          <div
            key={entry.id}
            className={`flex min-w-0 items-center gap-2 border px-2.5 py-2 ${
              styles?.card || 'border-rule bg-paper-raised'
            }`}
          >
            <span className="min-w-6 shrink-0 text-center text-xs font-semibold tabular-nums text-ink-muted">
              {preferEntrySeed || entry.elo_rank == null
                ? (entry.seed_label ?? (entry.seed != null ? `#${entry.seed}` : '–'))
                : `#${entry.elo_rank}`}
            </span>
            <div className="min-w-0 flex-1">
              <TeamMark team={entry.team} size="xs" showName link className="min-w-0" />
              {!preferEntrySeed && entry.elo_rank != null && entry.elo_rating != null ? (
                <p className="mt-0.5 text-[10px] uppercase tracking-[0.14em] text-ink-faint">
                  {Math.round(entry.elo_rating)} Elo
                </p>
              ) : null}
            </div>
            {standing ? <BracketStandingBadge standing={standing} stageFormat={stageFormat} /> : null}
          </div>
        )
      })}
    </div>
  )
}

export default EntrantGrid
