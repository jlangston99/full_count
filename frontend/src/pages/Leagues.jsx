/*
 * FILE GUIDE — Leagues.jsx
 * What this is: Directory of all leagues in the federation.
 * What the user sees: Searchable league table with region, type, and roster status.
 * API endpoints: GET /api/leagues, DELETE /api/leagues/:id
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import DeleteLeagueButton from '../components/DeleteLeagueButton.jsx'
import EditButton from '../components/EditButton.jsx'
import LeagueMark from '../components/LeagueMark.jsx'
import PillBadge from '../components/PillBadge.jsx'
import { LIST_ABBR_COLUMN } from '../lib/listColumns.jsx'
import { useJson } from '../lib/api.js'

/**
 * League directory page with searchable DataTable.
 */
function Leagues() {
  const leagues = useJson('/api/leagues')

  if (leagues.loading && !leagues.data) {
    return <LoadingState label="Loading league offices..." />
  }

  if (leagues.error) {
    return <ErrorState error={leagues.error} onRetry={leagues.reload} />
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="League Directory"
        title="All Leagues"
        subtitle="Scan every competition, its regional footprint, and its operating rules before drilling into standings and schedules."
        meta={[{ label: 'Leagues', value: String(leagues.data?.length || 0), tone: 'accent' }]}
        actions={
          <Link
            to="/create-league"
            className="inline-flex border border-link bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-link transition hover:bg-paper-deep"
          >
            Create league
          </Link>
        }
      />

      <Panel title="League Offices" subtitle="Dense high-level list of all playable leagues.">
        <DataTable
          rows={leagues.data || []}
          emptyText="No leagues found."
          sortable
          defaultSort={{ key: 'name', direction: 'asc' }}
          columns={[
            { ...LIST_ABBR_COLUMN, sortable: true },
            {
              key: 'name',
              header: 'League',
              render: (row) => <LeagueMark league={row} size="sm" showName link />,
            },
            { key: 'region', header: 'Region', sortable: false },
            { key: 'type', header: 'Type', sortable: false, render: (row) => <PillBadge value={row.type} /> },
            {
              key: 'prestige',
              header: 'Prestige',
              sortAccessor: (row) => Number(row.prestige),
            },
            {
              key: 'roster_ready',
              header: 'Rosters',
              sortable: false,
              render: (row) => (
                <PillBadge value={row.roster_ready ? 'Ready' : 'Incomplete'} tone={row.roster_ready ? 'accent' : 'warning'} />
              ),
            },
            { key: 'uses_dh', header: 'DH', sortable: false, render: (row) => (row.uses_dh ? 'Yes' : 'No') },
            {
              key: 'actions',
              header: '',
              sortable: false,
              render: (row) => (
                <div className="flex flex-wrap gap-2">
                  <EditButton to={`/leagues/${row.id}/edit`} compact />
                  <DeleteLeagueButton leagueId={row.id} compact onDeleted={leagues.reload} />
                </div>
              ),
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default Leagues
