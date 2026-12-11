/*
 * FILE GUIDE — News.jsx
 * What this is: Federation news feed from simulations and championships.
 * What the user sees: Headlines with type, team, and Day X, Year.
 * API endpoints: GET /api/news
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import TeamMark from '../components/TeamMark.jsx'
import PillBadge from '../components/PillBadge.jsx'
import { useJson } from '../lib/api.js'
import { formatSimWhen, statusLabel } from '../lib/format.js'

/**
 * News feed page listing simulation headlines.
 */
function News() {
  const news = useJson('/api/news?limit=50')

  if (news.loading && !news.data) {
    return <LoadingState label="Loading federation news..." />
  }

  if (news.error) {
    return <ErrorState error={news.error} onRetry={news.reload} />
  }

  const items = news.data || []

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="World Feed"
        title="News"
        subtitle="Bracket winners, awards, and recent simulation headlines."
        meta={[{ label: 'Stories', value: String(items.length), tone: 'accent' }]}
      />

      <Panel title="Latest headlines" subtitle="Championships and sim events across the federation.">
        <DataTable
          rows={items}
          emptyText="No news yet. Run a sim or complete a tournament stage."
          getRowKey={(row) => row.id}
          columns={[
            {
              key: 'headline',
              header: 'Headline',
              render: (row) => (
                <div>
                  <p className="font-semibold text-white">{row.headline}</p>
                  {row.detail ? <p className="mt-1 text-xs text-slate-400">{row.detail}</p> : null}
                </div>
              ),
            },
            {
              key: 'type',
              header: 'Type',
              render: (row) => <PillBadge value={statusLabel(row.type)} tone="accent" />,
            },
            { key: 'season', header: 'Season' },
            {
              key: 'team',
              header: 'Team',
              render: (row) => (row.team ? <TeamMark team={row.team} size="xs" showName link /> : '—'),
            },
            {
              key: 'when',
              header: 'When',
              render: (row) => formatSimWhen(row),
            },
            {
              key: 'link',
              header: '',
              render: (row) => {
                if (row.game_id) {
                  return (
                    <Link to={`/games/${row.game_id}`} className="text-xs font-semibold text-cyan-200 hover:text-cyan-100">
                      Game
                    </Link>
                  )
                }
                if (row.player_id) {
                  return (
                    <Link to={`/players/${row.player_id}`} className="text-xs font-semibold text-cyan-200 hover:text-cyan-100">
                      Player
                    </Link>
                  )
                }
                if (row.tournament_id) {
                  return (
                    <Link to={`/tournaments/${row.tournament_id}`} className="text-xs font-semibold text-cyan-200 hover:text-cyan-100">
                      Tournament
                    </Link>
                  )
                }
                return null
              },
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default News
