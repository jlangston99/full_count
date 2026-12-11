/*
 * FILE GUIDE — LeaderboardDetail.jsx
 * What this is: Paginated top-100 leaderboard for one batting or pitching stat.
 * What the user sees: Ranked list (100 per page) with the same filters as the hub.
 * API endpoints: GET /api/leaderboards/batting or /api/leaderboards/pitching
 */

import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import StatFilters from '../components/StatFilters.jsx'
import TeamMark from '../components/TeamMark.jsx'
import YearMultiSelect from '../components/YearMultiSelect.jsx'
import { useJson } from '../lib/api.js'
import { getBrandRowStyle } from '../lib/format.js'
import {
  BATTING_STATS,
  PITCHING_ASC_STATS,
  PITCHING_STATS,
  buildLeaderboardQuery,
  encodeIdList,
  encodeKeyList,
  formatLeaderStat,
  leaderboardItems,
  parseIdList,
  parseKeyList,
  resolveTournamentIdsForKeys,
  tournamentKeysFromIds,
} from '../lib/leaderboards.js'
import { useSeasonSelection } from '../lib/season.js'
import {
  describeStatFilterState,
  parseStatFilters,
  writeStatFiltersToParams,
} from '../lib/statFilters.js'

const PAGE_SIZE = 100

const filterControlClass =
  'rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none transition focus:border-cyan-400'

/**
 * Full paginated leaderboard for one stat category.
 */
function LeaderboardDetail() {
  const { side, stat } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const navigate = useNavigate()
  const { season, availableYears, years } = useSeasonSelection()
  const tournaments = useJson('/api/tournaments')

  const sideValid = side === 'batting' || side === 'pitching'
  const catalog = side === 'pitching' ? PITCHING_STATS : BATTING_STATS
  const meta = catalog.find((item) => item.value === stat) || null

  const selectedYears = (() => {
    const fromUrl = parseIdList(searchParams.get('seasons') || searchParams.get('years'))
    return fromUrl.length ? fromUrl.sort((a, b) => b - a) : [season]
  })()
  const yearSet = new Set(selectedYears)
  const includeLeague =
    searchParams.get('leaguePlay') !== '0' && searchParams.get('leagueSource') !== '0'
  const includeTournament =
    searchParams.get('tourneyPlay') === '1' ||
    (searchParams.has('tournamentSource') && searchParams.get('tournamentSource') !== '0')
  const includeNt = searchParams.get('ntPlay') === '1'
  const leagueIds = parseIdList(searchParams.get('leagues'))
  const tournamentKeys = (() => {
    const fromKeys = parseKeyList(searchParams.get('tournamentKeys'))
    if (fromKeys.length || searchParams.has('tournamentKeys')) {
      return fromKeys
    }
    const fromIds = parseIdList(searchParams.get('tournaments'))
    if (fromIds.length) {
      return tournamentKeysFromIds(tournaments.data || [], fromIds)
    }
    return []
  })()
  const tournamentIds = tournamentKeys.length
    ? resolveTournamentIdsForKeys(tournaments.data || [], tournamentKeys, yearSet)
    : parseIdList(searchParams.get('tournaments'))
  const minPa = Number(searchParams.get('minPa') || 50)
  const minIp = Number(searchParams.get('minIp') || 5)
  const page = Math.max(1, Number(searchParams.get('page') || 1) || 1)
  const offset = (page - 1) * PAGE_SIZE
  const statFilters = parseStatFilters(searchParams)
  const filterState = describeStatFilterState(statFilters)

  const query = buildLeaderboardQuery({
    side: sideValid ? side : 'batting',
    seasons: selectedYears,
    leagueIds,
    tournamentIds,
    includeLeague,
    includeTournament,
    includeNt,
    splitCompetitions: true,
    minPa: Number.isFinite(statFilters.minPa) ? statFilters.minPa : Number.isFinite(minPa) ? minPa : 1,
    minIp: Number.isFinite(statFilters.minIp) ? statFilters.minIp : Number.isFinite(minIp) ? minIp : 5,
    stat: meta?.value || 'ops_plus',
    limit: PAGE_SIZE,
    offset,
    split: statFilters.split,
    from: statFilters.from,
    to: statFilters.to,
    position: statFilters.position,
    parkAdjusted: statFilters.parkAdjusted,
  })
  const path =
    filterState.ok && (includeLeague || includeTournament || includeNt || statFilters.split || statFilters.from || statFilters.to)
      ? `/api/leaderboards/${sideValid ? side : 'batting'}?${query}`
      : null
  const leaders = useJson(path, {
    deps: [path],
    enabled: Boolean(meta) && sideValid && Boolean(path) && !tournaments.loading,
  })

  const items = leaderboardItems(leaders.data)
  const total = Number(leaders.data?.total || items.length)
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const ascending = side === 'pitching' && PITCHING_ASC_STATS.has(stat)

  const backQuery = (() => {
    const next = new URLSearchParams(searchParams)
    next.delete('page')
    const queryString = next.toString()
    return queryString ? `?${queryString}` : ''
  })()

  if (!sideValid || !meta) {
    return <Navigate to="/leaderboards" replace />
  }

  function updateParams(mutator) {
    const next = new URLSearchParams(searchParams)
    mutator(next)
    setSearchParams(next)
  }

  function setPage(nextPage) {
    updateParams((params) => {
      if (nextPage <= 1) {
        params.delete('page')
      } else {
        params.set('page', String(nextPage))
      }
    })
  }

  if (leaders.loading && !leaders.data) {
    return <LoadingState label={`Loading ${meta.label} leaders...`} />
  }

  if (leaders.error || years.error || tournaments.error) {
    return (
      <ErrorState
        error={leaders.error || years.error || tournaments.error}
        onRetry={() => [leaders, years, tournaments].forEach((queryState) => queryState.reload())}
      />
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Stat Office"
        title={`${meta.label} Leaders`}
        subtitle={`${side === 'batting' ? 'Hitting' : 'Pitching'} leaders — ${PAGE_SIZE} per page.${
          statFilters.parkAdjusted ? ' Rate stats are park-adjusted; counting stats stay raw.' : ''
        }`}
        meta={[
          { label: 'Years', value: selectedYears.join(', ') || '—', tone: 'accent' },
          { label: 'Page', value: `${page} / ${totalPages}`, tone: 'accent' },
          { label: 'Total', value: String(total) },
        ]}
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <Link
              to={`/leaderboards${backQuery}`}
              className="rounded-xl border border-slate-700 px-3 py-2 text-sm text-slate-200 transition hover:border-cyan-400 hover:text-cyan-100"
            >
              ← All boards
            </Link>
            <select
              value={stat}
              onChange={(event) => {
                const next = new URLSearchParams(searchParams)
                next.delete('page')
                navigate(`/leaderboards/${side}/${event.target.value}?${next.toString()}`)
              }}
              className={filterControlClass}
              aria-label="Stat"
            >
              {catalog.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
            <YearMultiSelect
              years={availableYears}
              selected={selectedYears}
              onChange={(nextYears) =>
                updateParams((params) => {
                  if (nextYears.length) {
                    params.set('seasons', nextYears.join(','))
                  } else {
                    params.delete('seasons')
                  }
                  params.delete('years')
                  params.delete('page')
                  if (tournamentKeys.length) {
                    const nextIds = resolveTournamentIdsForKeys(
                      tournaments.data || [],
                      tournamentKeys,
                      new Set(nextYears),
                    )
                    params.set('tournamentKeys', encodeKeyList(tournamentKeys))
                    params.set('tournaments', encodeIdList(nextIds))
                  }
                })
              }
            />
            <label className="flex items-center gap-2 text-sm text-slate-200">
              <input
                type="checkbox"
                checked={includeLeague}
                onChange={(event) =>
                  updateParams((params) => {
                    params.set('leaguePlay', event.target.checked ? '1' : '0')
                    params.delete('page')
                  })
                }
                className="accent-cyan-400"
              />
              League
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-200">
              <input
                type="checkbox"
                checked={includeTournament}
                onChange={(event) =>
                  updateParams((params) => {
                    params.set('tourneyPlay', event.target.checked ? '1' : '0')
                    params.delete('page')
                  })
                }
                className="accent-cyan-400"
              />
              Tournament
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-200">
              <input
                type="checkbox"
                checked={includeNt}
                onChange={(event) =>
                  updateParams((params) => {
                    params.set('ntPlay', event.target.checked ? '1' : '0')
                    params.delete('page')
                  })
                }
                className="accent-cyan-400"
              />
              National team
            </label>
          </div>
        }
      />

      <StatFilters
        filters={statFilters}
        onChange={(next) =>
          updateParams((params) => {
            writeStatFiltersToParams(params, next, { clearPage: true })
          })
        }
        side={side === 'pitching' ? 'pitching' : 'batting'}
      />

      <Panel
        title={`${meta.label}${ascending ? ' (lower is better)' : ''}`}
        subtitle={`Ranks ${(offset + 1).toLocaleString()}–${Math.min(offset + PAGE_SIZE, total).toLocaleString()} of ${total.toLocaleString()}.`}
      >
        {!filterState.ok ? (
          <p className="py-8 text-center text-sm text-amber-200">{filterState.message}</p>
        ) : leaders.data?.filter_note ? (
          <p className="py-8 text-center text-sm text-amber-200">{leaders.data.filter_note}</p>
        ) : items.length === 0 ? (
          <p className="py-8 text-center text-sm text-slate-500">No qualifiers for these filters.</p>
        ) : (
          <ol>
            {items.map((row, index) => (
              <li
                key={row.player_id}
                className="flex items-center gap-3 border-b border-slate-800/70 py-2.5 last:border-b-0"
                style={row.team ? getBrandRowStyle(row.team) : undefined}
              >
                <span className="w-10 shrink-0 text-right text-sm font-semibold tabular-nums text-slate-500">
                  {offset + index + 1}
                </span>
                <div className="min-w-0 flex-1">
                  <Link
                    to={`/players/${row.player_id}`}
                    className="truncate font-semibold text-cyan-200 hover:text-cyan-100"
                  >
                    {row.player_name}
                  </Link>
                </div>
                {row.team ? <TeamMark team={row.team} size="header" logoOnly link className="shrink-0" /> : null}
                <span className="w-16 shrink-0 text-right text-base font-semibold tabular-nums text-white">
                  {formatLeaderStat(row[stat], meta.digits)}
                </span>
              </li>
            ))}
          </ol>
        )}

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-800/80 pt-4">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => setPage(page - 1)}
            className="rounded-xl border border-slate-700 px-3 py-2 text-sm text-slate-200 transition enabled:hover:border-cyan-400 enabled:hover:text-cyan-100 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Previous
          </button>
          <p className="text-sm text-slate-400">
            Page {page} of {totalPages}
          </p>
          <button
            type="button"
            disabled={page >= totalPages}
            onClick={() => setPage(page + 1)}
            className="rounded-xl border border-slate-700 px-3 py-2 text-sm text-slate-200 transition enabled:hover:border-cyan-400 enabled:hover:text-cyan-100 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Next
          </button>
        </div>
      </Panel>
    </div>
  )
}

export default LeaderboardDetail
