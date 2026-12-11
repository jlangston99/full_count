/*
 * FILE GUIDE — NextEventResults.jsx
 * What this is: Results from the most recently simulated event.
 * What the user sees: Scores and highlights from latest sim step.
 * API endpoints: GET /api/results/latest
 */
// --- Section: Imports ---
import { Link, useLocation } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel, StatGrid } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import MatchupMark from '../components/MatchupMark.jsx'
import PillBadge from '../components/PillBadge.jsx'
import { useJson } from '../lib/api.js'
import { isDevToolsEnabled } from '../lib/devTools.js'
import { formatSimWhen, statusLabel } from '../lib/format.js'
import { countGamesInPayload, extractGamesFromPayload, extractHighlightsFromPayload, primarySimHeadline, summarizeSimPayload } from '../lib/simResults.js'

/**
 * React component: Detail Block.
 */
function DetailBlock({ label, value }) {
  if (value === null || value === undefined) {
    return null
  }

  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return (
      <div className="rounded-2xl border border-slate-800/80 bg-slate-950/60 p-4">
        <p className="text-xs font-semibold uppercase tracking-[0.22em] text-slate-500">{label}</p>
        <p className="mt-2 text-sm leading-6 text-slate-200">{String(value)}</p>
      </div>
    )
  }

  return (
    <div className="rounded-2xl border border-slate-800/80 bg-slate-950/60 p-4">
      <p className="text-xs font-semibold uppercase tracking-[0.22em] text-slate-500">{label}</p>
      <pre className="mt-3 overflow-x-auto text-xs leading-6 text-slate-300">
        {JSON.stringify(value, null, 2)}
      </pre>
    </div>
  )
}

/**
 * Latest simulation results page.
 */
function NextEventResults() {
  const location = useLocation()
  const latest = useJson('/api/results/latest', {
    deps: [location.key, location.state?.refreshKey || 0],
  })

  if (latest.loading && !latest.data) {
    return <LoadingState label="Loading the latest result package..." />
  }

  if (latest.error) {
    return <ErrorState error={latest.error} onRetry={latest.reload} />
  }

  if (!latest.data) {
    return (
      <EmptyState
        title="No results yet"
        description="Use Next Event or Bulk Sim in the header to create the first stored result."
      />
    )
  }

  const payload = latest.data.payload || {}
  const summary = summarizeSimPayload(payload, latest.data.result_type)
  const highlights = extractHighlightsFromPayload(payload)
  const headline = primarySimHeadline(payload) || latest.data.headline
  const totalGames = summary.gamesCount || countGamesInPayload(payload)
  const games = summary.games.length ? summary.games : extractGamesFromPayload(payload)
  const scalarDetails = Object.entries(payload).filter(
    ([key, value]) =>
      !['games', 'last_event', 'details'].includes(key) &&
      !Array.isArray(value) &&
      (typeof value !== 'object' || value === null),
  )
  const nestedDetails = Object.entries(payload).filter(
    ([key, value]) => !['games'].includes(key) && (Array.isArray(value) || (value && typeof value === 'object')),
  )
  const eventTypeLabel = statusLabel(payload.event_type || latest.data.result_type || 'event')
  const showDebugPayload = isDevToolsEnabled()

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Simulation Results"
        title="Latest Event Output"
        subtitle="Stored summary from the most recent sim transition."
        meta={[
          { label: 'Type', value: latest.data.result_type, tone: 'accent' },
          { label: 'Season', value: String(latest.data.season) },
          { label: 'Day', value: formatSimWhen({ ...latest.data, ...(latest.data.payload || {}) }) },
        ]}
      />

      <StatGrid
        items={[
          { label: 'Headline', value: headline, help: statusLabel(latest.data.result_type) },
          { label: 'Season', value: latest.data.season, help: 'Stored season tag' },
          {
            label: 'Day',
            value: formatSimWhen({ ...latest.data, ...(latest.data.payload || {}) }),
            help: 'In-world clock',
          },
          {
            label: 'Games Included',
            value: totalGames,
            help: totalGames
              ? 'Game records detected in this result'
              : summary.isBulk
                ? 'Bulk advance — stats updated without per-game logs'
                : `${eventTypeLabel} event may not include games`,
          },
          ...(summary.stepsAdvanced
            ? [{ label: 'Steps Advanced', value: summary.stepsAdvanced, help: 'Calendar events in bulk run' }]
            : []),
        ]}
      />

      {highlights.length ? (
        <Panel title="Headlines" subtitle="Championship and bracket milestones from this sim step.">
          <ul className="space-y-2">
            {highlights.map((item) => (
              <li key={item.headline} className="rounded-xl border border-amber-400/20 bg-amber-950/20 px-4 py-3">
                <p className="text-base font-semibold text-amber-100">{item.headline}</p>
                {item.detail ? <p className="mt-1 text-sm text-slate-400">{item.detail}</p> : null}
                {item.tournament_id ? (
                  <Link
                    to={`/tournaments/${item.tournament_id}`}
                    className="mt-2 inline-block text-xs font-semibold uppercase tracking-[0.18em] text-cyan-200 hover:text-cyan-100"
                  >
                    Open bracket →
                  </Link>
                ) : null}
              </li>
            ))}
          </ul>
        </Panel>
      ) : null}

      {summary.message || payload.message ? (
        <Panel title="Summary" subtitle="Human-readable outcome from the sim engine.">
          <p className="text-sm leading-7 text-slate-200">{summary.message || payload.message}</p>
          {payload.yearly_report_path || payload.yearly_report_season ? (
            <Link
              to={payload.yearly_report_path || `/yearly-report/${payload.yearly_report_season}`}
              className="mt-3 inline-block text-sm font-semibold text-cyan-200 hover:text-cyan-100"
            >
              Open yearly report →
            </Link>
          ) : null}
        </Panel>
      ) : null}

      {games.length ? (
        <Panel title="Game Results" subtitle="Direct game records returned by the latest sim step.">
          <DataTable
            rows={games}
            columns={[
              {
                key: 'matchup',
                header: 'Matchup',
                render: (row) =>
                  row.away_team && row.home_team ? (
                    <MatchupMark
                      awayTeam={row.away_team}
                      homeTeam={row.home_team}
                      gameId={row.game_id}
                      score={`${row.away_score} - ${row.home_score}`}
                    />
                  ) : (
                    <Link to={`/games/${row.game_id}`} className="font-semibold text-cyan-200 hover:text-cyan-100">
                      Game {row.game_id} · {row.away_score} - {row.home_score}
                    </Link>
                  ),
              },
              { key: 'status', header: 'Status', render: (row) => <PillBadge value={row.status} /> },
            ]}
          />
        </Panel>
      ) : null}

      {showDebugPayload && scalarDetails.length ? (
        <Panel title="Key Fields" subtitle="Top-level fields returned from the result payload (dev only).">
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {scalarDetails.map(([key, value]) => (
              <DetailBlock key={key} label={key} value={value} />
            ))}
          </div>
        </Panel>
      ) : null}

      {showDebugPayload && nestedDetails.length ? (
        <Panel title="Expanded Payload" subtitle="Nested payload sections captured for review (dev only).">
          <div className="grid gap-4 xl:grid-cols-2">
            {nestedDetails.map(([key, value]) => (
              <DetailBlock key={key} label={key} value={value} />
            ))}
          </div>
        </Panel>
      ) : null}
    </div>
  )
}

export default NextEventResults
