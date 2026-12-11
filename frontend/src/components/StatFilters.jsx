/*
 * FILE GUIDE — StatFilters.jsx
 * What this is: Shared URL-driven filter bar for splits, day range, position, and qualification.
 * What the user sees: Compact controls on leaderboards, player, and team stat views.
 * API endpoints: None directly — parent writes query params consumed by /api/leaderboards/*.
 */

import {
  DEFAULT_MIN_PA,
  DEFAULT_MIN_IP,
  POSITION_OPTIONS,
  SPLIT_OPTIONS,
  describeStatFilterState,
} from '../lib/statFilters.js'

const selectClass =
  'rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none transition focus:border-cyan-400'

const labelClass = 'block text-[11px] font-semibold uppercase tracking-[0.2em] text-slate-500'

/**
 * Shared stat filter bar. Parent owns URL state via `filters` + `onChange`.
 */
function StatFilters({
  filters,
  onChange,
  showSplit = true,
  showDates = true,
  showPosition = true,
  showQualified = true,
  showCompetition = false,
  side = 'both',
  className = '',
}) {
  const state = describeStatFilterState(filters)

  function patch(partial) {
    onChange({ ...filters, ...partial })
  }

  return (
    <div className={`space-y-3 rounded-xl border border-slate-800/80 bg-slate-950/30 p-4 ${className}`.trim()}>
      <div className="flex flex-wrap items-end gap-3">
        {showSplit ? (
          <label className="space-y-1">
            <span className={labelClass}>Split</span>
            <select
              value={SPLIT_OPTIONS.some((item) => item.value === filters.split) ? filters.split : ''}
              onChange={(event) => patch({ split: event.target.value })}
              className={selectClass}
              aria-label="Split"
            >
              {SPLIT_OPTIONS.map((option) => (
                <option key={option.value || 'all'} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        ) : null}

        {showDates ? (
          <>
            <label className="space-y-1">
              <span className={labelClass}>From day</span>
              <input
                type="number"
                min="1"
                max="366"
                placeholder="1"
                value={filters.from || ''}
                onChange={(event) => patch({ from: event.target.value })}
                className={selectClass}
                aria-label="From day"
              />
            </label>
            <label className="space-y-1">
              <span className={labelClass}>To day</span>
              <input
                type="number"
                min="1"
                max="366"
                placeholder="366"
                value={filters.to || ''}
                onChange={(event) => patch({ to: event.target.value })}
                className={selectClass}
                aria-label="To day"
              />
            </label>
          </>
        ) : null}

        {showPosition ? (
          <label className="space-y-1">
            <span className={labelClass}>Position</span>
            <select
              value={filters.position || ''}
              onChange={(event) => patch({ position: event.target.value })}
              className={selectClass}
              aria-label="Position"
            >
              {POSITION_OPTIONS.map((option) => (
                <option key={option.value || 'all-pos'} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        ) : null}

        {showQualified ? (
          <>
            <label className="inline-flex items-center gap-2 pb-2 text-sm text-slate-200">
              <input
                type="checkbox"
                checked={filters.qualified !== false}
                onChange={(event) => {
                  const checked = event.target.checked
                  patch({
                    qualified: checked,
                    minPa: checked ? (filters.minPa > 0 ? filters.minPa : DEFAULT_MIN_PA) : 0,
                    minIp: checked ? (filters.minIp > 0 ? filters.minIp : DEFAULT_MIN_IP) : 0,
                  })
                }}
                className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
              />
              Qualified
            </label>
            {side !== 'pitching' ? (
              <label className="space-y-1">
                <span className={labelClass}>Min PA</span>
                <input
                  type="number"
                  min={0}
                  value={Number.isFinite(filters.minPa) ? filters.minPa : DEFAULT_MIN_PA}
                  onChange={(event) =>
                    patch({ minPa: Math.max(0, Number(event.target.value) || 0) })
                  }
                  className={`${selectClass} w-24`}
                  aria-label="Minimum plate appearances"
                />
              </label>
            ) : null}
            {side !== 'batting' ? (
              <label className="space-y-1">
                <span className={labelClass}>Min IP</span>
                <input
                  type="number"
                  min={0}
                  step={0.1}
                  value={Number.isFinite(filters.minIp) ? filters.minIp : DEFAULT_MIN_IP}
                  onChange={(event) =>
                    patch({ minIp: Math.max(0, Number(event.target.value) || 0) })
                  }
                  className={`${selectClass} w-24`}
                  aria-label="Minimum innings pitched"
                />
              </label>
            ) : null}
          </>
        ) : null}

        {showCompetition ? (
          <>
            <label className="inline-flex items-center gap-2 pb-2 text-sm text-slate-200">
              <input
                type="checkbox"
                checked={filters.leaguePlay !== false}
                onChange={(event) => patch({ leaguePlay: event.target.checked })}
                className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
              />
              League
            </label>
            <label className="inline-flex items-center gap-2 pb-2 text-sm text-slate-200">
              <input
                type="checkbox"
                checked={Boolean(filters.tourneyPlay)}
                onChange={(event) => patch({ tourneyPlay: event.target.checked })}
                className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
              />
              Tournament
            </label>
            <label className="inline-flex items-center gap-2 pb-2 text-sm text-slate-200">
              <input
                type="checkbox"
                checked={Boolean(filters.ntPlay)}
                onChange={(event) => patch({ ntPlay: event.target.checked })}
                className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
              />
              National team
            </label>
          </>
        ) : null}
        <label className="inline-flex items-center gap-2 pb-2 text-sm text-slate-200">
          <input
            type="checkbox"
            checked={Boolean(filters.parkAdjusted)}
            onChange={(event) => patch({ parkAdjusted: event.target.checked })}
            className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
            aria-label="Park-adjusted rates"
          />
          Park-adjusted rates
        </label>
      </div>
      {filters.parkAdjusted ? (
        <p className="text-xs text-slate-400">
          OPS, ERA, wOBA, and similar rates use a simple home/road park scalar. Hits, home runs, strikeouts, and other counting stats stay raw.
        </p>
      ) : null}

      {!state.ok && state.message ? (
        <p className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-100" role="status">
          {state.message}
        </p>
      ) : null}
    </div>
  )
}

export default StatFilters
