/*
 * FILE GUIDE — Leaderboards.jsx
 * What this is: Two-column hitting/pitching leaderboards with competition filters.
 * What the user sees: Top-10 boards per stat, expandable +10, links to full top-100 pages.
 * API endpoints: GET /api/leagues, /api/tournaments, /api/leaderboards/batting|pitching
 */

import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import StatFilters from '../components/StatFilters.jsx'
import TeamMark from '../components/TeamMark.jsx'
import YearMultiSelect from '../components/YearMultiSelect.jsx'
import { useJson } from '../lib/api.js'
import {
  buildCsvFilename,
  buildLeaderboardsCsvTable,
  downloadCsvText,
  rowsToCsv,
  seasonFilenamePart,
} from '../lib/csvExport.js'
import { getBrandRowStyle } from '../lib/format.js'
import {
  BATTING_STATS,
  PITCHING_ASC_STATS,
  PITCHING_STATS,
  buildLeaderboardQuery,
  bundleTournamentsByIdentity,
  encodeIdList,
  encodeKeyList,
  formatLeaderStat,
  leaderboardItems,
  parseIdList,
  parseKeyList,
  resolveTournamentIdsForKeys,
  sortLeaders,
  tournamentKeysFromIds,
} from '../lib/leaderboards.js'
import { useSeasonSelection } from '../lib/season.js'
import { withParkAdjustedStats } from '../lib/parkAdjustment.js'
import {
  describeStatFilterState,
  parseStatFilters,
  writeStatFiltersToParams,
} from '../lib/statFilters.js'

/**
 * One compact leaderboard board for a single stat category.
 */
function StatBoard({
  side,
  statDef,
  rows,
  visibleCount,
  onExpand,
  filterQuery,
}) {
  const ascending = Boolean(statDef.ascending) || PITCHING_ASC_STATS.has(statDef.value)
  const ranked = useMemo(
    () => sortLeaders(rows, statDef.value, ascending).slice(0, visibleCount),
    [rows, statDef.value, ascending, visibleCount],
  )
  const fullPath = `/leaderboards/${side}/${statDef.value}${filterQuery ? `?${filterQuery}` : ''}`

  return (
    <section className="rounded-xl border border-slate-800/80 bg-slate-950/40">
      <div className="flex items-center justify-between gap-3 border-b border-slate-800/80 px-3 py-2.5">
        <Link
          to={fullPath}
          className="text-sm font-semibold tracking-wide text-cyan-200 transition hover:text-cyan-100"
          title={`Open top 100 ${statDef.label}`}
        >
          {statDef.label}
        </Link>
        <Link
          to={fullPath}
          className="text-[11px] font-medium uppercase tracking-[0.18em] text-slate-500 transition hover:text-slate-300"
        >
          Top 100
        </Link>
      </div>
      <ol className="divide-y divide-slate-800/70">
        {ranked.length === 0 ? (
          <li className="px-3 py-4 text-sm text-slate-500">No qualified players.</li>
        ) : (
          ranked.map((row, index) => (
            <li
              key={`${statDef.value}-${row.player_id}`}
              className="flex items-center gap-3 px-3 py-2"
              style={row.team ? getBrandRowStyle(row.team) : undefined}
            >
              <span className="w-5 shrink-0 text-right text-xs tabular-nums text-slate-500">
                {index + 1}
              </span>
              <div className="min-w-0 flex-1">
                <Link
                  to={`/players/${row.player_id}`}
                  className="block truncate text-sm font-semibold text-cyan-200 hover:text-cyan-100"
                >
                  {row.player_name}
                </Link>
              </div>
              {row.team ? <TeamMark team={row.team} size="header" logoOnly link /> : null}
              <span className="w-14 shrink-0 text-right text-sm font-semibold tabular-nums text-slate-100">
                {formatLeaderStat(row[statDef.value], statDef.digits)}
              </span>
            </li>
          ))
        )}
      </ol>
      <div className="flex items-center justify-between gap-2 border-t border-slate-800/80 px-3 py-2">
        <button
          type="button"
          onClick={onExpand}
          disabled={ranked.length < visibleCount || rows.length <= visibleCount}
          className="text-xs font-medium text-slate-400 transition hover:text-cyan-200 disabled:cursor-default disabled:opacity-40"
        >
          +10 more
        </button>
        <span className="text-[11px] tabular-nums text-slate-600">
          {Math.min(visibleCount, ranked.length)} shown
        </span>
      </div>
    </section>
  )
}

/**
 * Hitting | Pitching leaderboards hub.
 */
function Leaderboards() {
  const [searchParams, setSearchParams] = useSearchParams()
  const { season, availableYears, seasonState, latest, years } = useSeasonSelection()
  const leagues = useJson('/api/leagues')
  const tournaments = useJson('/api/tournaments')

  const selectedYears = useMemo(() => {
    const fromUrl = parseIdList(searchParams.get('seasons'))
    if (fromUrl.length) {
      return fromUrl.sort((a, b) => b - a)
    }
    return [season]
  }, [searchParams, season])

  const includeLeague = searchParams.get('leaguePlay') !== '0'
  const includeTournament = searchParams.get('tourneyPlay') === '1'
  const includeNt = searchParams.get('ntPlay') === '1'

  const selectedLeagueIds = useMemo(() => {
    const fromUrl = parseIdList(searchParams.get('leagues'))
    if (fromUrl.length || searchParams.has('leagues')) {
      return fromUrl
    }
    return (leagues.data || []).map((item) => item.id)
  }, [searchParams, leagues.data])

  const statFilters = useMemo(() => parseStatFilters(searchParams), [searchParams])
  const filterState = useMemo(() => describeStatFilterState(statFilters), [statFilters])
  const minPa = statFilters.minPa
  const minIp = statFilters.minIp

  const yearSet = useMemo(() => new Set(selectedYears), [selectedYears])
  const tournamentsForYears = useMemo(() => {
    const rows = tournaments.data || []
    return rows.filter((item) => yearSet.has(item.season))
  }, [tournaments.data, yearSet])

  const tournamentBundles = useMemo(
    () => bundleTournamentsByIdentity(tournamentsForYears),
    [tournamentsForYears],
  )
  const clubBundles = useMemo(
    () => tournamentBundles.filter((bundle) => !bundle.national),
    [tournamentBundles],
  )
  const nationalBundles = useMemo(
    () => tournamentBundles.filter((bundle) => bundle.national),
    [tournamentBundles],
  )

  // Selection is by series key (name/abbr), not per-year edition id.
  const selectedTournamentKeys = useMemo(() => {
    const fromKeys = parseKeyList(searchParams.get('tournamentKeys'))
    if (fromKeys.length || searchParams.has('tournamentKeys')) {
      return fromKeys
    }
    const fromIds = parseIdList(searchParams.get('tournaments'))
    if (fromIds.length || searchParams.has('tournaments')) {
      return tournamentKeysFromIds(tournaments.data || [], fromIds)
    }
    return []
  }, [searchParams, tournaments.data])

  const selectedTournamentIds = useMemo(
    () =>
      resolveTournamentIdsForKeys(
        tournaments.data || [],
        selectedTournamentKeys,
        yearSet,
      ),
    [tournaments.data, selectedTournamentKeys, yearSet],
  )
  const competitionKeys = useMemo(() => {
    const clubKeys = new Set(clubBundles.map((bundle) => bundle.key))
    const nationalKeys = new Set(nationalBundles.map((bundle) => bundle.key))
    return selectedTournamentKeys.filter((key) => {
      if (clubKeys.has(key)) return includeTournament
      if (nationalKeys.has(key)) return includeNt
      return false
    })
  }, [selectedTournamentKeys, clubBundles, nationalBundles, includeTournament, includeNt])
  const competitionTournamentIds = useMemo(
    () => resolveTournamentIdsForKeys(tournaments.data || [], competitionKeys, yearSet),
    [tournaments.data, competitionKeys, yearSet],
  )

  const filterQuery = useMemo(() => {
    const params = new URLSearchParams()
    if (selectedYears.length) {
      params.set('seasons', selectedYears.join(','))
    }
    params.set('leaguePlay', includeLeague ? '1' : '0')
    params.set('tourneyPlay', includeTournament ? '1' : '0')
    params.set('ntPlay', includeNt ? '1' : '0')
    if (includeLeague && selectedLeagueIds.length) {
      params.set('leagues', encodeIdList(selectedLeagueIds))
    }
    if ((includeTournament || includeNt) && selectedTournamentKeys.length) {
      params.set('tournamentKeys', encodeKeyList(selectedTournamentKeys))
      if (selectedTournamentIds.length) {
        params.set('tournaments', encodeIdList(selectedTournamentIds))
      }
    }
    writeStatFiltersToParams(params, {
      ...statFilters,
      leaguePlay: includeLeague,
      tourneyPlay: includeTournament,
      ntPlay: includeNt,
    })
    return params.toString()
  }, [
    selectedYears,
    includeLeague,
    includeTournament,
    includeNt,
    selectedLeagueIds,
    selectedTournamentKeys,
    selectedTournamentIds,
    statFilters,
  ])

  const battingUrl = useMemo(() => {
    const leagueOn = includeLeague && selectedLeagueIds.length > 0
    const tournamentOn = includeTournament && competitionTournamentIds.length > 0 && clubBundles.some((bundle) => competitionKeys.includes(bundle.key))
    const ntOn = includeNt && nationalBundles.some((bundle) => competitionKeys.includes(bundle.key))
    const splitOrDate = Boolean(statFilters.split || statFilters.from || statFilters.to)
    if (!leagueOn && !tournamentOn && !ntOn && !splitOrDate) {
      return null
    }
    if (!filterState.ok) {
      return null
    }
    const query = buildLeaderboardQuery({
      side: 'batting',
      seasons: selectedYears,
      leagueIds: selectedLeagueIds,
      tournamentIds: competitionTournamentIds,
      includeLeague: leagueOn || Boolean(statFilters.split),
      includeTournament: tournamentOn,
      includeNt: ntOn,
      splitCompetitions: true,
      minPa: Number.isFinite(minPa) ? minPa : 1,
      // Volume sort so each board can re-rank among the busiest qualifiers.
      stat: 'pa',
      limit: 2000,
      split: statFilters.split,
      from: statFilters.from,
      to: statFilters.to,
      position: statFilters.position,
    })
    return `/api/leaderboards/batting?${query}`
  }, [
    selectedYears,
    selectedLeagueIds,
    selectedTournamentIds,
    competitionTournamentIds,
    competitionKeys,
    clubBundles,
    nationalBundles,
    includeLeague,
    includeTournament,
    includeNt,
    minPa,
    statFilters,
    filterState.ok,
  ])

  const pitchingUrl = useMemo(() => {
    const leagueOn = includeLeague && selectedLeagueIds.length > 0
    const tournamentOn = includeTournament && competitionTournamentIds.length > 0 && clubBundles.some((bundle) => competitionKeys.includes(bundle.key))
    const ntOn = includeNt && nationalBundles.some((bundle) => competitionKeys.includes(bundle.key))
    const splitOrDate = Boolean(statFilters.split || statFilters.from || statFilters.to)
    if (!leagueOn && !tournamentOn && !ntOn && !splitOrDate) {
      return null
    }
    if (!filterState.ok) {
      return null
    }
    const query = buildLeaderboardQuery({
      side: 'pitching',
      seasons: selectedYears,
      leagueIds: selectedLeagueIds,
      tournamentIds: competitionTournamentIds,
      includeLeague: leagueOn || Boolean(statFilters.split),
      includeTournament: tournamentOn,
      includeNt: ntOn,
      splitCompetitions: true,
      minIp: Number.isFinite(minIp) ? minIp : 1,
      stat: 'ip',
      limit: 2000,
      split: statFilters.split,
      from: statFilters.from,
      to: statFilters.to,
      position: statFilters.position,
    })
    return `/api/leaderboards/pitching?${query}`
  }, [
    selectedYears,
    selectedLeagueIds,
    selectedTournamentIds,
    competitionTournamentIds,
    competitionKeys,
    clubBundles,
    nationalBundles,
    includeLeague,
    includeTournament,
    includeNt,
    minIp,
    statFilters,
    filterState.ok,
  ])

  const batting = useJson(battingUrl, {
    deps: [battingUrl],
    enabled: Boolean(battingUrl),
  })
  const pitching = useJson(pitchingUrl, {
    deps: [pitchingUrl],
    enabled: Boolean(pitchingUrl),
  })

  const battingRows = useMemo(
    () => leaderboardItems(batting.data).map((row) => withParkAdjustedStats(row, statFilters.parkAdjusted)),
    [batting.data, statFilters.parkAdjusted],
  )
  const pitchingRows = useMemo(
    () => leaderboardItems(pitching.data).map((row) => withParkAdjustedStats(row, statFilters.parkAdjusted)),
    [pitching.data, statFilters.parkAdjusted],
  )

  const [visibleByStat, setVisibleByStat] = useState({})

  function visibleFor(key) {
    return visibleByStat[key] || 10
  }

  function expandStat(key) {
    setVisibleByStat((prev) => ({ ...prev, [key]: (prev[key] || 10) + 10 }))
  }

  function patchParams(mutator) {
    const next = new URLSearchParams(searchParams)
    mutator(next)
    setSearchParams(next)
  }

  function setYears(nextYears) {
    const nextYearSet = new Set(nextYears)
    const nextTournamentIds = resolveTournamentIdsForKeys(
      tournaments.data || [],
      selectedTournamentKeys,
      nextYearSet,
    )
    patchParams((next) => {
      if (!nextYears.length) {
        next.delete('seasons')
      } else {
        next.set('seasons', nextYears.join(','))
      }
      if (includeTournament && selectedTournamentKeys.length) {
        next.set('tournamentKeys', encodeKeyList(selectedTournamentKeys))
        next.set('tournaments', encodeIdList(nextTournamentIds))
      }
    })
  }

  function toggleLeague(leagueId) {
    const set = new Set(selectedLeagueIds)
    if (set.has(leagueId)) {
      set.delete(leagueId)
    } else {
      set.add(leagueId)
    }
    patchParams((next) => {
      next.set('leagues', encodeIdList([...set]))
      next.set('leaguePlay', '1')
    })
  }

  function writeTournamentSelection(nextKeys, { tourneyPlay, ntPlay } = {}) {
    const nextIds = resolveTournamentIdsForKeys(tournaments.data || [], nextKeys, yearSet)
    patchParams((next) => {
      next.set('tournamentKeys', encodeKeyList(nextKeys))
      next.set('tournaments', encodeIdList(nextIds))
      if (tourneyPlay != null) next.set('tourneyPlay', tourneyPlay ? '1' : '0')
      if (ntPlay != null) next.set('ntPlay', ntPlay ? '1' : '0')
    })
  }

  function toggleTournamentKey(tournamentKey) {
    const set = new Set(selectedTournamentKeys)
    if (set.has(tournamentKey)) {
      set.delete(tournamentKey)
    } else {
      set.add(tournamentKey)
    }
    const national = nationalBundles.some((bundle) => bundle.key === tournamentKey)
    writeTournamentSelection([...set], national ? { ntPlay: true } : { tourneyPlay: true })
  }

  function setCompetitionSide(side, checked) {
    const sideKeys = new Set((side === 'nt' ? nationalBundles : clubBundles).map((bundle) => bundle.key))
    const next = new Set(selectedTournamentKeys)
    if (checked) {
      for (const key of sideKeys) next.add(key)
    } else {
      for (const key of sideKeys) next.delete(key)
    }
    writeTournamentSelection([...next], side === 'nt' ? { ntPlay: checked } : { tourneyPlay: checked })
  }

  // When leagues first load and URL has no leagues=, seed all league ids once.
  useEffect(() => {
    if (!leagues.data?.length || searchParams.has('leagues') || !includeLeague) {
      return
    }
    patchParams((next) => {
      next.set(
        'leagues',
        encodeIdList(leagues.data.map((item) => item.id)),
      )
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps -- seed once when leagues arrive
  }, [leagues.data])

  const loading =
    (leagues.loading || tournaments.loading || years.loading || batting.loading || pitching.loading) &&
    !batting.data &&
    !pitching.data

  const leaderboardsReady =
    Boolean(batting.data || pitching.data) && !batting.loading && !pitching.loading

  function exportLeaderboardsCsv() {
    if (!leaderboardsReady) {
      return
    }
    const table = buildLeaderboardsCsvTable({
      battingRows,
      pitchingRows,
      visibleByStat,
    })
    const filename = buildCsvFilename([
      'leaderboards',
      seasonFilenamePart(selectedYears),
      includeLeague ? 'league' : null,
      includeTournament ? 'tournament' : null,
      includeNt ? 'nt' : null,
    ])
    downloadCsvText(rowsToCsv(table.headers, table.rows), filename)
  }

  if (loading) {
    return <LoadingState label="Loading leaderboards..." />
  }

  if (leagues.error || tournaments.error || years.error || batting.error || pitching.error) {
    return (
      <ErrorState
        error={leagues.error || tournaments.error || years.error || batting.error || pitching.error}
        onRetry={() =>
          [leagues, tournaments, years, seasonState, latest, batting, pitching].forEach((query) =>
            query.reload(),
          )
        }
      />
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Stat Office"
        title="Leaderboards"
        subtitle="Hitting and pitching leaders by competition — expand a board or open the full top 100."
        meta={[
          {
            label: 'Years',
            value: selectedYears.length ? selectedYears.join(', ') : '—',
            tone: 'accent',
          },
          {
            label: 'Sources',
            value: [
              includeLeague ? 'League' : null,
              includeTournament ? 'Tournament' : null,
              includeNt ? 'NT' : null,
            ]
              .filter(Boolean)
              .join(' + ') || 'None',
            tone: 'accent',
          },
        ]}
        actions={
          <button
            type="button"
            disabled={!leaderboardsReady}
            onClick={exportLeaderboardsCsv}
            className="rounded-xl border border-slate-700 px-3 py-1.5 text-sm text-slate-200 transition hover:border-cyan-400 hover:text-cyan-100 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Export CSV
          </button>
        }
      />

      <div className="space-y-4 rounded-xl border border-slate-800/80 bg-slate-950/30 p-4">
        <div className="flex flex-wrap items-end gap-3">
          <div className="space-y-1">
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-slate-500">Years</p>
            <YearMultiSelect years={availableYears} selected={selectedYears} onChange={setYears} />
          </div>
        </div>

        <StatFilters
          filters={statFilters}
          onChange={(next) =>
            patchParams((params) => {
              writeStatFiltersToParams(params, next)
            })
          }
          className="border-0 bg-transparent p-0"
        />

        {!filterState.ok ? null : batting.data?.filter_note || pitching.data?.filter_note ? (
          <p className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-100" role="status">
            {batting.data?.filter_note || pitching.data?.filter_note}
          </p>
        ) : null}

        <div className="grid gap-4 lg:grid-cols-2">
          <fieldset className="space-y-2">
            <legend className="flex items-center gap-3 text-[11px] font-semibold uppercase tracking-[0.2em] text-slate-500">
              <label className="inline-flex items-center gap-2 normal-case tracking-normal text-sm text-slate-200">
                <input
                  type="checkbox"
                  checked={includeLeague}
                  onChange={(event) =>
                    patchParams((next) => next.set('leaguePlay', event.target.checked ? '1' : '0'))
                  }
                  className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
                />
                League play
              </label>
            </legend>
            <div className={`flex flex-wrap gap-x-4 gap-y-2 ${includeLeague ? '' : 'opacity-40'}`}>
              {(leagues.data || []).map((league) => (
                <label key={league.id} className="inline-flex items-center gap-2 text-sm text-slate-300">
                  <input
                    type="checkbox"
                    disabled={!includeLeague}
                    checked={selectedLeagueIds.includes(league.id)}
                    onChange={() => toggleLeague(league.id)}
                    className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
                  />
                  {league.abbreviation || league.name}
                </label>
              ))}
            </div>
          </fieldset>

          <fieldset className="space-y-2">
            <legend className="flex items-center gap-3 text-[11px] font-semibold uppercase tracking-[0.2em] text-slate-500">
              <label className="inline-flex items-center gap-2 normal-case tracking-normal text-sm text-slate-200">
                <input
                  type="checkbox"
                  checked={includeTournament}
                  onChange={(event) => setCompetitionSide('club', event.target.checked)}
                  className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
                />
                Tournament play
              </label>
            </legend>
            <div className={`flex flex-wrap gap-x-4 gap-y-2 ${includeTournament ? '' : 'opacity-40'}`}>
              {clubBundles.length === 0 ? (
                <p className="text-sm text-slate-500">No club tournaments in selected years.</p>
              ) : (
                clubBundles.map((bundle) => (
                  <label
                    key={bundle.key}
                    className="inline-flex items-center gap-2 text-sm text-slate-300"
                  >
                    <input
                      type="checkbox"
                      disabled={!includeTournament}
                      checked={selectedTournamentKeys.includes(bundle.key)}
                      onChange={() => toggleTournamentKey(bundle.key)}
                      className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
                    />
                    {bundle.label}
                  </label>
                ))
              )}
            </div>
          </fieldset>

          <fieldset className="space-y-2">
            <legend className="flex items-center gap-3 text-[11px] font-semibold uppercase tracking-[0.2em] text-slate-500">
              <label className="inline-flex items-center gap-2 normal-case tracking-normal text-sm text-slate-200">
                <input
                  type="checkbox"
                  checked={includeNt}
                  onChange={(event) => setCompetitionSide('nt', event.target.checked)}
                  className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
                />
                National team
              </label>
            </legend>
            <div className={`flex flex-wrap gap-x-4 gap-y-2 ${includeNt ? '' : 'opacity-40'}`}>
              {nationalBundles.length === 0 ? (
                <p className="text-sm text-slate-500">No national-team events in selected years.</p>
              ) : (
                nationalBundles.map((bundle) => (
                  <label
                    key={bundle.key}
                    className="inline-flex items-center gap-2 text-sm text-slate-300"
                  >
                    <input
                      type="checkbox"
                      disabled={!includeNt}
                      checked={selectedTournamentKeys.includes(bundle.key)}
                      onChange={() => toggleTournamentKey(bundle.key)}
                      className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
                    />
                    {bundle.label}
                  </label>
                ))
              )}
            </div>
          </fieldset>
        </div>
      </div>

      <div className="grid items-start gap-6 xl:grid-cols-2">
        <Panel title="Hitting" subtitle="Qualified hitters — name, team mark, and the category value.">
          <div className="grid gap-4 sm:grid-cols-2">
            {BATTING_STATS.map((statDef) => (
              <StatBoard
                key={statDef.value}
                side="batting"
                statDef={statDef}
                rows={battingRows}
                visibleCount={visibleFor(`batting-${statDef.value}`)}
                onExpand={() => expandStat(`batting-${statDef.value}`)}
                filterQuery={filterQuery}
              />
            ))}
          </div>
        </Panel>

        <Panel title="Pitching" subtitle="Qualified pitchers — name, team mark, and the category value.">
          <div className="grid gap-4 sm:grid-cols-2">
            {PITCHING_STATS.map((statDef) => (
              <StatBoard
                key={statDef.value}
                side="pitching"
                statDef={statDef}
                rows={pitchingRows}
                visibleCount={visibleFor(`pitching-${statDef.value}`)}
                onExpand={() => expandStat(`pitching-${statDef.value}`)}
                filterQuery={filterQuery}
              />
            ))}
          </div>
        </Panel>
      </div>
    </div>
  )
}

export default Leaderboards
