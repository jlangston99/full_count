/*
 * FILE GUIDE — RaceStandings.jsx
 * What this is: Swiss Pool Race board — one column per occupied W-L record.
 * What the user sees: Record columns sorted by win%, green when qualified, red when eliminated.
 * API endpoints: None; uses tournament stage groups already loaded by the page
 */
// --- Section: Imports ---
import TeamMark from './TeamMark.jsx'
import { resolveStandings } from './PoolStandings.jsx'
import { buildRaceBoard, raceColumnHeading, summarizeRaceBoard } from '../lib/raceBoard.js'


// --- Section: Constants ---
const COLUMN_TONE = {
  qualified: 'border-success/20 bg-success/10',
  eliminated: 'border-danger/20 bg-danger/10',
  'still-in': 'border-rule bg-paper-raised',
}

const HEADER_TONE = {
  qualified: 'border-success/20 text-success',
  eliminated: 'border-danger/20 text-danger',
  'still-in': 'border-rule text-ink',
}

const TONE_LABEL = {
  qualified: 'Qualified',
  eliminated: 'Eliminated',
  'still-in': 'Still in',
}

/**
 * One record column. The team list scrolls so a 128-name bucket stays usable.
 */
function RaceColumn({ bucket }) {
  const tone = bucket.tone || 'still-in'
  return (
    <section
      className={`flex max-h-[28rem] w-full shrink-0 flex-col border md:w-56 ${COLUMN_TONE[tone]}`}
      aria-label={`${bucket.label}, ${TONE_LABEL[tone]}`}
    >
      <header className={`shrink-0 border-b px-3 py-2 text-xs font-bold uppercase tracking-[0.16em] ${HEADER_TONE[tone]}`}>
        {raceColumnHeading(bucket)}
      </header>
      <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto overscroll-contain px-2 py-2">
        {bucket.teams.map((row) => (
          <li
            key={row.team?.id ?? row.entry?.id}
            className="px-1 py-1"
            style={{ contentVisibility: 'auto', containIntrinsicSize: 'auto 1.75rem' }}
          >
            <TeamMark team={row.team} size="xs" showName link labelClassName="font-bold text-ink" />
          </li>
        ))}
      </ul>
    </section>
  )
}

/**
 * Counts above the board.
 */
function RaceSummary({ summary }) {
  return (
    <p className="text-xs font-bold uppercase tracking-[0.16em]">
      <span className="text-success">{summary.qualified} qualified</span>
      <span className="mx-2 text-ink-faint">·</span>
      <span className="text-ink">{summary.stillIn} still in</span>
      <span className="mx-2 text-ink-faint">·</span>
      <span className="text-danger">{summary.eliminated} eliminated</span>
    </p>
  )
}

/**
 * Record board for one pool group.
 */
function RaceGroupBoard({ group, winsToAdvance, lossesToEliminate, preferEntrySeed, showName }) {
  const buckets = buildRaceBoard(resolveStandings(group), {
    winsToAdvance,
    lossesToEliminate,
    preferEntrySeed,
  })
  const summary = summarizeRaceBoard(buckets)

  return (
    <div className="space-y-3">
      {showName ? (
        <h4 className="font-display text-base font-bold text-ink">{group.name}</h4>
      ) : null}
      <RaceSummary summary={summary} />
      {buckets.length ? (
        <div className="flex flex-col gap-3 md:flex-row md:items-start md:overflow-x-auto md:pb-1">
          {buckets.map((bucket) => (
            <RaceColumn key={bucket.key} bucket={bucket} />
          ))}
        </div>
      ) : (
        <p className="text-sm text-ink-muted">No teams assigned.</p>
      )}
    </div>
  )
}

/**
 * Swiss Pool Race standings. Pool, fixed Swiss, and round robin stay on PoolStandings.
 */
function RaceStandings({
  groups = [],
  winsToAdvance = 4,
  lossesToEliminate = 4,
  preferEntrySeed = true,
}) {
  if (!groups.length) {
    return null
  }

  const showName = groups.length > 1

  return (
    <div className="space-y-6">
      {groups.map((group) => (
        <RaceGroupBoard
          key={group.id ?? group.name}
          group={group}
          winsToAdvance={winsToAdvance}
          lossesToEliminate={lossesToEliminate}
          preferEntrySeed={preferEntrySeed}
          showName={showName}
        />
      ))}
    </div>
  )
}

export default RaceStandings
