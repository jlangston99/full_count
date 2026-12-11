/*
 * FILE GUIDE — Teams.jsx
 * What this is: Directory of all club teams.
 * What the user sees: Filterable team list with city, country, league.
 * API endpoints: GET /api/teams
 */
// --- Section: Imports ---
import { useMemo } from 'react'
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EditButton from '../components/EditButton.jsx'
import {
  LIST_ABBR_COLUMN,
  LIST_CITY_COLUMN,
  LIST_COUNTRY_COLUMN,
  LIST_REGION_COLUMN,
  LIST_TEAM_COLUMN,
} from '../lib/listColumns.jsx'
import { useJson } from '../lib/api.js'
import { formatRecord, getBrandRowStyle, groupBy } from '../lib/format.js'
import { STANDINGS_WIN_PCT_COLUMN } from '../lib/standingsColumns.jsx'


// --- Section: Constants ---
const teamTableColumns = [
  LIST_ABBR_COLUMN,
  LIST_TEAM_COLUMN,
  LIST_CITY_COLUMN,
  LIST_REGION_COLUMN,
  LIST_COUNTRY_COLUMN,
  {
    key: 'record',
    header: 'Record',
    render: (row) => formatRecord(row.wins, row.losses),
  },
  STANDINGS_WIN_PCT_COLUMN,
  {
    key: 'actions',
    header: '',
    render: (row) => <EditButton to={`/teams/${row.id}/edit`} compact />,
  },
]

/**
 * Club teams directory page.
 */
function Teams() {
  const teams = useJson('/api/teams')

  const { clubByLeague, unmatchedCities } = useMemo(() => {
    const rows = (teams.data || []).filter((row) => !row.is_national)
    const grouped = Object.entries(groupBy(rows, (row) => row.league_name || 'Independent')).sort(([a], [b]) =>
      a.localeCompare(b),
    )
    const unmatched = rows.filter((row) => row.city_geography_match === false).map((row) => row.city || row.name)
    return {
      clubByLeague: grouped,
      unmatchedCities: unmatched,
    }
  }, [teams.data])

  if (teams.loading && !teams.data) {
    return <LoadingState label="Loading club directory..." />
  }

  if (teams.error) {
    return <ErrorState error={teams.error} onRetry={teams.reload} />
  }

  const clubCount = (teams.data || []).filter((row) => !row.is_national).length

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Club Directory"
        title="Teams"
        subtitle="Browse clubs by league. City names resolve against geography.xml when possible."
        meta={[{ label: 'Clubs', value: String(clubCount), tone: 'accent' }]}
        actions={
          <Link
            to="/teams/new"
            className="inline-flex border border-link bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-link transition hover:bg-paper-deep"
          >
            Add team
          </Link>
        }
      />

      {unmatchedCities.length ? (
        <p className="rounded-xl border border-amber-500/30 bg-amber-950/30 px-4 py-3 text-sm text-amber-100">
          Cities marked with * were not matched in geography.xml: {unmatchedCities.join(', ')}.
        </p>
      ) : null}

      <div className="space-y-6">
        {clubByLeague.map(([leagueName, leagueTeams]) => (
          <Panel
            key={leagueName}
            title={leagueName}
            subtitle={`${leagueTeams.length} clubs · ${leagueTeams[0]?.league_abbreviation || '—'}`}
          >
            <DataTable
              rows={[...leagueTeams].sort((a, b) => (a.name || '').localeCompare(b.name || ''))}
              emptyText="No teams found."
              getRowStyle={(row) => getBrandRowStyle(row)}
              maxVisibleRows={16}
              columns={teamTableColumns}
            />
          </Panel>
        ))}
      </div>
    </div>
  )
}

export default Teams
