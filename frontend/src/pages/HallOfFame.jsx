/*
 * FILE GUIDE — HallOfFame.jsx
 * What this is: Commissioner Hall of Fame index with visible induction rule.
 * What the user sees: Formula docs, induction classes, and links to player plaques.
 * API endpoints: GET /api/hof
 */
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel, StatGrid } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EntityLink from '../components/EntityLink.jsx'
import { useJson } from '../lib/api.js'

function HallOfFame() {
  const query = useJson('/api/hof')

  if (query.loading && !query.data) {
    return <LoadingState label="Loading Hall of Fame..." />
  }

  if (query.error) {
    return <ErrorState error={query.error} onRetry={query.reload} />
  }

  const data = query.data || {}
  const rule = data.rule || {}
  const classes = data.classes || []
  const config = rule.config || {}

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="World building"
        title="Hall of Fame"
        subtitle="Documented induction rule — career totals plus awards, after a retirement wait."
        meta={[
          { label: 'Inductees', value: String(data.count || 0), tone: 'accent' },
          { label: 'Classes', value: String(classes.length) },
        ]}
      />

      <StatGrid
        items={[
          { label: 'Wait years', value: config.wait_years ?? '—', help: 'Seasons after retirement before eligibility' },
          { label: 'Min points', value: config.min_points ?? '—', help: 'Formula threshold to enter a class' },
          { label: 'Class size', value: config.max_class_size ?? '—', help: 'Maximum inductees per class season' },
          { label: 'Interval', value: config.induction_interval ?? '—', help: 'Seasons between induction classes' },
        ]}
      />

      <Panel title="Induction rule" subtitle="Deterministic formula — same inputs always produce the same class.">
        <dl className="grid gap-4 text-sm text-slate-300 md:grid-cols-2">
          <div>
            <dt className="text-xs uppercase tracking-wide text-slate-500">Eligibility</dt>
            <dd className="mt-1">{rule.eligibility || '—'}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wide text-slate-500">Schedule</dt>
            <dd className="mt-1">{rule.schedule || '—'}</dd>
          </div>
          <div className="md:col-span-2">
            <dt className="text-xs uppercase tracking-wide text-slate-500">Score</dt>
            <dd className="mt-1 font-mono text-xs leading-relaxed text-cyan-100/90">{rule.score || '—'}</dd>
          </div>
          <div className="md:col-span-2">
            <dt className="text-xs uppercase tracking-wide text-slate-500">Selection</dt>
            <dd className="mt-1">{rule.selection || '—'}</dd>
          </div>
        </dl>
      </Panel>

      {classes.length ? (
        classes.map((hofClass) => (
          <Panel
            key={hofClass.class_season}
            title={`Class of ${hofClass.class_season}`}
            subtitle={`${(hofClass.inductees || []).length} inductee(s)`}
          >
            <DataTable
              rows={hofClass.inductees || []}
              emptyText="No inductees in this class."
              columns={[
                {
                  key: 'player',
                  header: 'Player',
                  render: (row) =>
                    row.player_id ? (
                      <EntityLink type="player" id={row.player_id}>
                        {row.player_name || `Player ${row.player_id}`}
                      </EntityLink>
                    ) : (
                      '—'
                    ),
                },
                { key: 'position', header: 'Pos', render: (row) => row.position || '—' },
                {
                  key: 'retired_season',
                  header: 'Retired',
                  render: (row) => row.retired_season ?? '—',
                },
                {
                  key: 'points',
                  header: 'Points',
                  render: (row) => (row.points != null ? Number(row.points).toFixed(1) : '—'),
                },
                {
                  key: 'plaque',
                  header: '',
                  render: (row) =>
                    row.player_id ? (
                      <Link
                        to={`/hof/players/${row.player_id}`}
                        className="text-xs text-amber-200/90 hover:text-amber-100"
                      >
                        Plaque
                      </Link>
                    ) : null,
                },
              ]}
            />
          </Panel>
        ))
      ) : (
        <Panel title="No classes yet" subtitle="Induction runs in the offseason once enough retired careers clear the wait and point threshold.">
          <p className="text-sm text-slate-400">
            Retire a great career, wait the configured years, and confirm offseason to open a class.
          </p>
        </Panel>
      )}
    </div>
  )
}

export default HallOfFame
