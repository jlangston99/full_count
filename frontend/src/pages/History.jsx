/*
 * FILE GUIDE — History.jsx
 * What this is: One archive page for a season's history and its frozen yearbook.
 * What the user sees: A single year picker, the snapshot (champs, awards, blurbs),
 *   and the standings / tournament archive for that same year.
 * API endpoints: GET /api/history/seasons, /api/season/state, /api/leagues,
 *   /api/history/standings, /api/history/tournaments, /api/almanac/years
 *   (yearbook body: GET /api/almanac/year/:year)
 */
// --- Section: Imports ---
import { useEffect, useMemo } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel, StatGrid } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EntityLink from '../components/EntityLink.jsx'
import SeasonFilter from '../components/SeasonFilter.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { useJson } from '../lib/api.js'
import { formatRecord, SIM_EPOCH_YEAR, statusLabel } from '../lib/format.js'
import { filterInWorldSeasons, leagueDetailPath } from '../lib/season.js'
import { STANDINGS_WIN_PCT_COLUMN } from '../lib/standingsColumns.jsx'
import { formatClubNameWithSpot } from '../lib/standings.js'
import { YearbookSection } from './Yearbook.jsx'
import {
  LIST_ABBR_COLUMN,
  LIST_CITY_COLUMN,
  LIST_COUNTRY_COLUMN,
  LIST_REGION_COLUMN,
} from '../lib/listColumns.jsx'

/**
 * Combined history archive and frozen yearbook. One year picker drives both.
 */
function History() {
  const location = useLocation()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const seasons = useJson('/api/history/seasons')
  const snapshotYears = useJson('/api/almanac/years')
  const seasonState = useJson('/api/season/state')
  const leagues = useJson('/api/leagues')
  const selectedLeague = searchParams.get('league') || ''
  const requestedSeason = Number(searchParams.get('season'))

  const season = useMemo(() => {
    if (requestedSeason && requestedSeason >= SIM_EPOCH_YEAR) {
      return requestedSeason
    }
    const frozen = filterInWorldSeasons(snapshotYears.data?.seasons)
    if (frozen.length) {
      return frozen[0]
    }
    if (snapshotYears.loading && !snapshotYears.data) {
      return null
    }
    const current = seasonState.data?.season
    const years = filterInWorldSeasons(seasons.data)
    return years.length > 1 && current ? years.find((year) => year < current) || years[1] : years[0] || current || SIM_EPOCH_YEAR
  }, [requestedSeason, snapshotYears.data, snapshotYears.loading, seasonState.data, seasons.data])

  const availableYears = useMemo(() => {
    const current = seasonState.data?.season
    const list = filterInWorldSeasons([
      ...(seasons.data || []),
      ...(snapshotYears.data?.seasons || []),
    ])
    const unique = [...new Set(list)].filter((year) => year !== current)
    if (season && season >= SIM_EPOCH_YEAR && !unique.includes(season)) {
      unique.push(season)
    }
    return unique.sort((a, b) => b - a)
  }, [seasons.data, snapshotYears.data, seasonState.data, season])

  const standings = useJson(
    season ? `/api/history/standings/${season}${selectedLeague ? `?league=${selectedLeague}` : ''}` : null,
    { enabled: Boolean(season), deps: [season, selectedLeague] },
  )
  const tournaments = useJson(season ? `/api/history/tournaments/${season}` : null, {
    enabled: Boolean(season),
    deps: [season],
  })

  useEffect(() => {
    if (requestedSeason || !season) {
      return
    }
    const next = new URLSearchParams(searchParams)
    next.set('season', String(season))
    const hash = location.hash
    navigate(`${location.pathname}?${next.toString()}${hash}`, { replace: true })
  }, [requestedSeason, season, searchParams, navigate, location.pathname, location.hash])

  function setSeason(value) {
    const next = new URLSearchParams(searchParams)
    next.set('season', String(value))
    setSearchParams(next)
  }

  function setLeague(value) {
    const next = new URLSearchParams(searchParams)
    if (value) {
      next.set('league', value)
    } else {
      next.delete('league')
    }
    setSearchParams(next)
  }

  if (!season || ((seasons.loading || standings.loading || tournaments.loading) && !standings.data && !tournaments.data)) {
    return <LoadingState label="Loading history archive..." />
  }

  if (seasons.error || standings.error || tournaments.error) {
    return (
      <ErrorState
        error={seasons.error || standings.error || tournaments.error}
        onRetry={() => [seasons, standings, tournaments].forEach((q) => q.reload())}
      />
    )
  }

  const rows = standings.data || []
  const champions = rows.filter((row) => row.final_standing === 1)
  const tournamentRows = tournaments.data || []
  const completedTournaments = tournamentRows.filter((row) => !row.in_progress)

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="History & Almanac"
        title={`History · ${season}`}
        subtitle="One year at a time: the frozen yearbook and the season archive. The picker reads that year's snapshot."
        meta={[
          { label: 'Season', value: String(season), tone: 'accent' },
          { label: 'Teams', value: String(rows.length) },
          { label: 'Tournaments', value: String(tournamentRows.length) },
        ]}
        actions={
          <div className="flex flex-wrap gap-3">
            <SeasonFilter season={season} years={availableYears} onChange={setSeason} />
            <button
              type="button"
              onClick={() => window.print()}
              className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-ink hover:border-ink/40"
            >
              Print
            </button>
            <Link
              to={`/yearly-report/${season}`}
              className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-ink hover:border-ink/40"
            >
              Yearly report
            </Link>
            <Link
              to={`/review/${season}`}
              className="rounded-xl border border-violet-500/40 bg-violet-500/10 px-3 py-2 text-sm text-violet-100 hover:border-violet-400"
            >
              Year in review
            </Link>
            {selectedLeague ? (
              <>
                <Link
                  to={leagueDetailPath(selectedLeague, season)}
                  className="rounded-xl border border-cyan-500/40 bg-cyan-500/10 px-3 py-2 text-sm text-cyan-100 hover:border-cyan-400"
                >
                  Open league detail
                </Link>
                <Link
                  to={`/almanac/league/${selectedLeague}/${season}`}
                  className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-100 hover:border-amber-400"
                >
                  Season almanac
                </Link>
                <Link
                  to={`/records/league/${selectedLeague}`}
                  className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-100 hover:border-emerald-400"
                >
                  Record books
                </Link>
              </>
            ) : null}
            <select
              value={selectedLeague}
              onChange={(event) => setLeague(event.target.value)}
              className="rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none focus:border-cyan-400"
            >
              <option value="">All leagues</option>
              {(leagues.data || []).map((league) => (
                <option key={league.id} value={league.id}>
                  {league.name}
                </option>
              ))}
            </select>
          </div>
        }
      />

      <YearbookSection season={season} />

      <StatGrid
        items={[
          { label: 'Season', value: season, help: 'Archived year' },
          { label: 'Teams logged', value: rows.length, help: 'Season history rows' },
          { label: 'League #1 finishes', value: champions.length, help: 'final_standing = 1' },
          { label: 'Tournaments', value: completedTournaments.length, help: 'Completed cups this season' },
        ]}
      />

      <Panel title="Season standings archive" subtitle="Sortable historical table — use filters above to narrow league.">
        <DataTable
          rows={rows}
          emptyText="No archived standings for this season."
          filterable
          filterPlaceholder="Filter teams..."
          filterKeys={['name', 'abbreviation', 'league_name', 'city', 'country', 'region_abbreviation', 'country_abbreviation', 'nick_name']}
          sortable
          defaultSort={{ key: 'final_standing', direction: 'asc' }}
          columns={[
            LIST_ABBR_COLUMN,
            {
              key: 'team',
              header: 'Team',
              sortAccessor: (row) => row.name || '',
              render: (row) => (
                <TeamMark
                  team={{ ...row, name: formatClubNameWithSpot({
                    name: row.name,
                    movement: row.movement,
                    qualifications: row.qualifications,
                    spot_marker: row.spot_marker,
                  }) }}
                  size="xs"
                  showName
                  link
                  brandLabel
                />
              ),
            },
            LIST_CITY_COLUMN,
            LIST_REGION_COLUMN,
            LIST_COUNTRY_COLUMN,
            { key: 'league_name', header: 'League', render: (row) => (
              <span className="inline-flex flex-wrap items-center gap-2">
                <Link
                  to={leagueDetailPath(row.league_id, season)}
                  className="text-cyan-200 hover:text-cyan-100"
                >
                  {row.league_name}
                </Link>
                {row.league_id ? (
                  <Link
                    to={`/almanac/league/${row.league_id}/${season}`}
                    className="text-xs text-amber-200/90 hover:text-amber-100"
                  >
                    Almanac
                  </Link>
                ) : null}
              </span>
            ) },
            { key: 'record', header: 'Record', render: (row) => formatRecord(row.wins, row.losses) },
            STANDINGS_WIN_PCT_COLUMN,
            { key: 'final_standing', header: 'Finish' },
            { key: 'movement', header: 'Movement', render: (row) => row.movement || '—' },
          ]}
        />
      </Panel>

      <Panel title={`Tournaments · ${season}`} subtitle="Completed cups and live events for this season.">
        <DataTable
          rows={tournamentRows}
          emptyText="No completed tournaments this season."
          filterable
          filterPlaceholder="Filter tournaments..."
          filterKeys={['name', 'abbreviation', 'type', 'champion.team_name', 'runner_up.team_name']}
          sortable
          defaultSort={{ key: 'name', direction: 'asc' }}
          getRowKey={(row) => row.tournament_id}
          rowClassName={(row) => (row.in_progress ? 'opacity-70' : '')}
          columns={[
            {
              key: 'name',
              header: 'Tournament',
              render: (row) => (
                <span className="inline-flex flex-wrap items-center gap-2">
                  <Link to={`/tournaments/${row.tournament_id}`} className="font-semibold text-cyan-200 hover:text-cyan-100">
                    {row.name}
                  </Link>
                  {row.abbreviation ? (
                    <span className="text-xs uppercase tracking-wide text-ink-faint">{row.abbreviation}</span>
                  ) : null}
                  {row.almanac_path ? (
                    <Link to={row.almanac_path} className="text-xs text-amber-200/90 hover:text-amber-100">
                      Almanac
                    </Link>
                  ) : null}
                </span>
              ),
            },
            { key: 'type', header: 'Type', render: (row) => statusLabel(row.type) },
            {
              key: 'champion',
              header: 'Champion',
              render: (row) =>
                row.in_progress ? (
                  <span className="text-sm italic text-ink-muted">In progress</span>
                ) : row.champion?.team_id ? (
                  <span className="inline-flex items-center gap-2">
                    <TeamMark team={row.champion} size="xs" />
                    <EntityLink type="team" id={row.champion.team_id} className="text-ink">
                      {row.champion.team_name || row.champion.abbreviation}
                    </EntityLink>
                  </span>
                ) : (
                  '—'
                ),
            },
            {
              key: 'runner_up',
              header: 'Runner-up',
              render: (row) =>
                row.in_progress || !row.runner_up?.team_id ? (
                  '—'
                ) : (
                  <span className="inline-flex items-center gap-2">
                    <TeamMark team={row.runner_up} size="xs" />
                    <EntityLink type="team" id={row.runner_up.team_id} className="text-ink">
                      {row.runner_up.team_name || row.runner_up.abbreviation}
                    </EntityLink>
                  </span>
                ),
            },
            {
              key: 'status',
              header: 'Status',
              render: (row) => (row.in_progress ? 'In progress' : statusLabel(row.status)),
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default History
