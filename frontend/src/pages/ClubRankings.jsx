/*
 * FILE GUIDE — ClubRankings.jsx
 * What this is: Worldwide club power rankings, Nations-style.
 * What the user sees: One table ordered by Power. League checkboxes hide clubs;
 *   the rank stays the global rank. National teams are not listed.
 * API endpoints: GET /api/club-rankings
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import LeagueMark from '../components/LeagueMark.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { LIST_ABBR_COLUMN } from '../lib/listColumns.jsx'
import { useJson } from '../lib/api.js'
import { getBrandRowStyle, teamName } from '../lib/format.js'
import { STANDINGS_TABLE_TEXT_CLASS } from '../lib/standings.js'

/**
 * Columns for the worldwide club power table.
 * Rank is the global competition rank (same number as standings Pwr#).
 */
function buildClubRankingColumns(leagueById) {
  return [
    {
      key: 'power_rank',
      header: 'Rank',
      title: 'Worldwide club rank. Same global rank standings shows as Pwr#.',
      sortAccessor: (row) => row.power_rank ?? Number.MAX_SAFE_INTEGER,
      render: (row) => (row.power_rank != null ? `#${row.power_rank}` : '—'),
    },
    LIST_ABBR_COLUMN,
    {
      key: 'name',
      header: 'Club',
      sortAccessor: (row) => teamName(row),
      render: (row) => <TeamMark team={row} size="xs" showName link />,
    },
    {
      key: 'league',
      header: 'League',
      sortAccessor: (row) => leagueById.get(row.league_id)?.name || row.league_name || '',
      render: (row) => {
        const league = leagueById.get(row.league_id)
        if (league) {
          return <LeagueMark league={league} size="xs" showName link />
        }
        if (row.league_id) {
          return (
            <Link to={`/leagues/${row.league_id}`} className="font-semibold text-ink hover:text-link-hover">
              {row.league_name || 'League'}
            </Link>
          )
        }
        return '—'
      },
    },
    {
      key: 'power_rating',
      header: 'Power',
      title: 'Club power Elo. Same number as standings Power.',
      sortAccessor: (row) => row.power_rating ?? 0,
      render: (row) => (row.power_rating != null ? Math.round(row.power_rating) : '—'),
    },
    {
      key: 'power_games',
      header: 'Games',
      sortAccessor: (row) => row.power_games ?? 0,
      render: (row) => row.power_games ?? 0,
    },
  ]
}

/**
 * Worldwide club power page. Unchecked leagues drop out of the table;
 * remaining rows keep their global rank.
 */
function ClubRankings() {
  const rankings = useJson('/api/club-rankings')
  // null means every league is included (the default).
  const [selectedLeagueIds, setSelectedLeagueIds] = useState(null)

  const leagues = rankings.data?.leagues || []
  const clubs = rankings.data?.clubs || []
  const formulaNote = rankings.data?.formula_note || ''

  const leagueById = useMemo(() => {
    const lookup = new Map()
    for (const league of leagues) {
      lookup.set(league.id, league)
    }
    return lookup
  }, [leagues])

  const columns = useMemo(() => buildClubRankingColumns(leagueById), [leagueById])

  const visibleClubs = useMemo(() => {
    return clubs.filter((club) => {
      if (club.is_national || club.league_id == null) {
        return false
      }
      if (selectedLeagueIds === null) {
        return true
      }
      return selectedLeagueIds.has(club.league_id)
    })
  }, [clubs, selectedLeagueIds])

  const worldLeader = clubs[0]
  const selectedCount = selectedLeagueIds === null ? leagues.length : selectedLeagueIds.size
  const leagueMeta = !leagues.length
    ? '—'
    : selectedLeagueIds === null
      ? 'All'
      : `${selectedCount} of ${leagues.length}`

  function leagueChecked(leagueId) {
    return selectedLeagueIds === null || selectedLeagueIds.has(leagueId)
  }

  function toggleLeague(leagueId) {
    setSelectedLeagueIds((current) => {
      const next = new Set(current ?? leagues.map((league) => league.id))
      if (next.has(leagueId)) {
        next.delete(leagueId)
      } else {
        next.add(leagueId)
      }
      return next
    })
  }

  if (rankings.loading && !rankings.data) {
    return <LoadingState label="Loading club rankings..." />
  }

  if (rankings.error) {
    return <ErrorState error={rankings.error} onRetry={rankings.reload} />
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Club Baseball"
        title="Club Rankings"
        subtitle="One worldwide table ordered by Power. Uncheck a league to hide its clubs; the rank stays the global rank."
        meta={[
          { label: 'Clubs', value: String(visibleClubs.length), tone: 'accent' },
          { label: 'Leagues', value: leagueMeta },
          {
            label: 'No. 1',
            value: worldLeader?.power_rank
              ? `${teamName(worldLeader)} · ${Math.round(worldLeader.power_rating)}`
              : '—',
            ...(worldLeader?.id
              ? { to: `/teams/${worldLeader.id}`, title: `Open ${teamName(worldLeader)}` }
              : {}),
          },
        ]}
      />

      <Panel
        title="Rankings"
        subtitle={
          selectedLeagueIds === null
            ? 'All leagues. Rank is the worldwide club rank.'
            : `${visibleClubs.length} clubs in the selected leagues. Rank is still the worldwide rank.`
        }
      >
        <fieldset className="mb-4 space-y-2">
          <legend className="flex flex-wrap items-center gap-3 text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">
            Leagues
            <button
              type="button"
              className="normal-case tracking-normal text-xs font-semibold text-link hover:text-link-hover"
              onClick={() => setSelectedLeagueIds(null)}
            >
              All
            </button>
            <button
              type="button"
              className="normal-case tracking-normal text-xs font-semibold text-link hover:text-link-hover"
              onClick={() => setSelectedLeagueIds(new Set())}
            >
              None
            </button>
          </legend>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {leagues.map((league) => (
              <label key={league.id} className="inline-flex items-center gap-2 text-sm text-ink">
                <input
                  type="checkbox"
                  checked={leagueChecked(league.id)}
                  onChange={() => toggleLeague(league.id)}
                  aria-label={league.name}
                />
                {league.abbreviation || league.name}
              </label>
            ))}
          </div>
        </fieldset>

        <DataTable
          rows={visibleClubs}
          emptyText={
            selectedLeagueIds !== null && selectedLeagueIds.size === 0
              ? 'Select at least one league.'
              : 'No clubs found.'
          }
          sortable
          filterable
          filterPlaceholder="Filter clubs..."
          defaultSort={{ key: 'power_rank', direction: 'asc' }}
          getRowKey={(row) => row.id}
          getRowStyle={(row) => getBrandRowStyle(row)}
          tableClassName={STANDINGS_TABLE_TEXT_CLASS}
          maxVisibleRows={24}
          columns={columns}
        />

        {formulaNote ? (
          <p className="mt-4 text-sm leading-6 text-ink-muted">{formulaNote}</p>
        ) : null}
      </Panel>
    </div>
  )
}

export default ClubRankings
