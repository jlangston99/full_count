/*
 * FILE GUIDE — HallOfFamePlaque.jsx
 * What this is: Single inductee plaque (career line, clubs, awards).
 * What the user sees: Formal HOF plaque detail for one player.
 * API endpoints: GET /api/hof/players/:id
 */
import { Link, useParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel, StatGrid } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EntityLink from '../components/EntityLink.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { useJson } from '../lib/api.js'

function HallOfFamePlaque() {
  const { playerId } = useParams()
  const query = useJson(`/api/hof/players/${playerId}`, { deps: [playerId] })

  if (query.loading && !query.data) {
    return <LoadingState label="Loading plaque..." />
  }

  if (query.error) {
    return <ErrorState error={query.error} onRetry={query.reload} />
  }

  const data = query.data || {}
  const plaque = data.plaque || {}
  const career = plaque.career_line || {}
  const clubs = plaque.clubs || []
  const awards = plaque.awards || []
  const components = plaque.formula_snapshot?.components || {}

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Hall of Fame"
        title={data.player_name || `Player ${playerId}`}
        subtitle={`Inducted in the Class of ${data.class_season}${data.position ? ` · ${data.position}` : ''}`}
        meta={[
          { label: 'Points', value: data.points != null ? Number(data.points).toFixed(1) : '—', tone: 'accent' },
          { label: 'Retired', value: String(data.retired_season ?? '—') },
        ]}
        actions={
          <div className="flex flex-wrap gap-3">
            <Link
              to="/hof"
              className="rounded-xl border border-slate-700 bg-slate-900/80 px-3 py-2 text-sm text-slate-100 hover:border-cyan-400"
            >
              Hall index
            </Link>
            <Link
              to={`/players/${playerId}`}
              className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-100 hover:border-amber-400"
            >
              Player page
            </Link>
          </div>
        }
      />

      <StatGrid
        items={[
          { label: 'Seasons', value: career.seasons ?? 0, help: 'Career seasons with stats' },
          { label: 'Games', value: career.games ?? 0, help: 'Career games' },
          { label: 'Hits / HR / RBI', value: `${career.hits ?? 0} / ${career.hr ?? 0} / ${career.rbi ?? 0}`, help: 'Career batting line' },
          { label: 'W / SO / SV', value: `${career.wins ?? 0} / ${career.so ?? 0} / ${career.sv ?? 0}`, help: 'Career pitching line' },
          { label: 'IP', value: career.ip ?? 0, help: 'Career innings pitched' },
          {
            label: 'Score parts',
            value: `${components.batting ?? 0} + ${components.pitching ?? 0} + ${components.awards ?? 0}`,
            help: 'Batting + pitching + award points',
          },
        ]}
      />

      <Panel title="Clubs" subtitle="Teams appearing on career season lines.">
        {clubs.length ? (
          <ul className="flex flex-wrap gap-3">
            {clubs.map((club) => (
              <li key={`${club.team_id}-${club.season_first}`} className="text-sm text-slate-300">
                {club.team ? (
                  <TeamMark team={club.team} size="xs" showName link />
                ) : (
                  <span>{club.name}</span>
                )}
                <span className="ml-2 text-xs text-slate-500">from {club.season_first}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-slate-500">No club history on record.</p>
        )}
      </Panel>

      <Panel title="Awards" subtitle="Season honors counted toward induction points.">
        <DataTable
          rows={awards}
          emptyText="No awards on this plaque."
          columns={[
            { key: 'season', header: 'Season' },
            {
              key: 'award',
              header: 'Award',
              render: (row) => row.award_label || row.award_type,
            },
            {
              key: 'pos',
              header: 'Pos',
              render: (row) => row.position || '—',
            },
            {
              key: 'link',
              header: '',
              render: (row) =>
                row.league_id ? (
                  <Link
                    to={`/almanac/league/${row.league_id}/${row.season}`}
                    className="text-xs text-amber-200/90 hover:text-amber-100"
                  >
                    Almanac
                  </Link>
                ) : row.tournament_id ? (
                  <Link
                    to={`/almanac/tournament/${row.tournament_id}`}
                    className="text-xs text-amber-200/90 hover:text-amber-100"
                  >
                    Almanac
                  </Link>
                ) : null,
            },
          ]}
        />
      </Panel>

      <p className="text-xs text-slate-500">
        Full dossier:{' '}
        <EntityLink type="player" id={Number(playerId)}>
          {data.player_name || `Player ${playerId}`}
        </EntityLink>
      </p>
    </div>
  )
}

export default HallOfFamePlaque
