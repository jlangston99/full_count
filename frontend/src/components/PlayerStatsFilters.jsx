/*
 * FILE GUIDE — PlayerStatsFilters.jsx
 * What this is: The player Stats filter row — competitions, years, and one split.
 * What the user sees: League and tournament checkboxes, start/end year, and home/away or vs L/R.
 * API endpoints: None. The parent writes the page URL.
 */

import SplitSelector from './SplitSelector.jsx'

const controlClass =
  'w-24 border border-rule bg-paper-deep px-2 py-1.5 text-sm text-ink outline-none transition focus:border-link'

const groupLabel = 'text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-faint'

/**
 * Three filter groups on one row for the player Stats table.
 */
function PlayerStatsFilters({
  leagues = [],
  tournaments = [],
  leagueSelection = null,
  tournamentSelection = null,
  yearStart,
  yearEnd,
  onToggleLeague,
  onToggleTournament,
  onYearStart,
  onYearEnd,
  split,
  onSplit,
  yearError = '',
}) {
  const leagueChecked = (id) => leagueSelection == null || leagueSelection.has(String(id ?? 'none'))
  const tournamentChecked = (id) => tournamentSelection == null || tournamentSelection.has(String(id))

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-4 overflow-x-auto pb-1">
        <div className="flex shrink-0 items-center gap-3" role="group" aria-label="Leagues and tournaments">
          <span className={groupLabel}>Include</span>
          {leagues.map((item) => (
            <label key={`league-${item.id}`} className="inline-flex items-center gap-1.5 whitespace-nowrap text-sm text-ink" title={item.title}>
              <input
                type="checkbox"
                checked={leagueChecked(item.id)}
                onChange={(event) => onToggleLeague(item.id, event.target.checked)}
                aria-label={`Include ${item.title || item.label}`}
              />
              {item.label}
            </label>
          ))}
          {tournaments.map((item) => (
            <label key={`tournament-${item.id}`} className="inline-flex items-center gap-1.5 whitespace-nowrap text-sm text-ink" title={item.title}>
              <input
                type="checkbox"
                checked={tournamentChecked(item.id)}
                onChange={(event) => onToggleTournament(item.id, event.target.checked)}
                aria-label={`Include ${item.title || item.label}`}
              />
              {item.label}
            </label>
          ))}
          {!leagues.length && !tournaments.length ? (
            <span className="text-sm text-ink-muted">No competitions yet</span>
          ) : null}
        </div>

        <span className="h-6 w-px shrink-0 bg-rule" aria-hidden="true" />

        <div className="flex shrink-0 items-center gap-2" role="group" aria-label="Years">
          <span className={groupLabel}>Years</span>
          <label className="flex items-center gap-1.5 text-sm text-ink">
            <span className="text-ink-muted">Start</span>
            <input
              type="number"
              className={controlClass}
              value={yearStart ?? ''}
              aria-label="Start year"
              onChange={(event) => onYearStart(event.target.value)}
            />
          </label>
          <label className="flex items-center gap-1.5 text-sm text-ink">
            <span className="text-ink-muted">End</span>
            <input
              type="number"
              className={controlClass}
              value={yearEnd ?? ''}
              aria-label="End year"
              onChange={(event) => onYearEnd(event.target.value)}
            />
          </label>
        </div>

        <span className="h-6 w-px shrink-0 bg-rule" aria-hidden="true" />

        <div className="flex shrink-0 items-center gap-2">
          <span className={groupLabel}>Split</span>
          <SplitSelector value={split} onChange={onSplit} />
        </div>
      </div>
      {yearError ? (
        <p className="text-sm text-amber-200" role="status">
          {yearError}
        </p>
      ) : null}
    </div>
  )
}

export default PlayerStatsFilters
