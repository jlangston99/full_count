/*
 * FILE GUIDE — TeamDetail.jsx
 * What this is: Club or national team profile page (SIM-244 franchise history dashboard).
 * What the user sees: Header W-L + last title, Big XII current/max table (when on),
 *   year-by-year history with almanac links, season performance timeline
 *   (GB / placement / XII tier), awards/HOF hooks, roster, schedule, stats, and Elo history.
 * API endpoints: GET /api/teams/:id, profile, roster, schedule, stats, timeline, elo-history;
 *   GET /api/free-agency/payroll-band (SIM-515 advisory band for clubs);
 *   POST /api/teams/:id/retired-numbers;
 *   profile.rivals is listed here; add/remove lives on the team editor (RivalryEditor);
 *   park context via team.ballpark from the team payload (links to /parks/:id).
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import AuthoringNextStrip from '../components/AuthoringNextStrip.jsx'
import DataTable from '../components/DataTable.jsx'
import { franchiseEventTableColumns } from '../components/FranchiseEventsTable.jsx'
import EloHistoryChart from '../components/EloHistoryChart.jsx'
import SeasonTimelineChart from '../components/SeasonTimelineChart.jsx'
import EditButton from '../components/EditButton.jsx'
import EntityLink from '../components/EntityLink.jsx'
import { ActionButton, StatusBanner } from '../components/AuthoringKit.jsx'
import LeagueMark from '../components/LeagueMark.jsx'
import LogoBadge from '../components/LogoBadge.jsx'
import MatchupMark from '../components/MatchupMark.jsx'
import CityText from '../components/CityText.jsx'
import PillBadge from '../components/PillBadge.jsx'
import StatFilters from '../components/StatFilters.jsx'
import { postJson, useJson } from '../lib/api.js'
import { parkAdjustedNumber } from '../lib/parkAdjustment.js'
import {
  formatContractMoney,
  formatDecimal,
  formatNumber,
  formatRecord,
  formatSimWhen,
  formatWinPct,
  getBrandPanelStyle,
  resolveAssetUrl,
  sortByDate,
  teamName,
} from '../lib/format.js'
import { listLogoVariantSlots } from '../lib/logoUsage.js'
import {
  describeStatFilterState,
  filterStatLines,
  parseStatFilters,
  writeStatFiltersToParams,
} from '../lib/statFilters.js'
import { teamNextActions } from '../lib/authoringNext.js'
import { BIG_XII_FAMILY_HREF } from '../lib/tournamentAuthoring.js'

/**
 * React component: Stat Box.
 */
function StatBox({ label, box, help, to, subtext = true, bestFinishSubtext = true }) {
  const display = box?.display ?? box?.count ?? '—'
  const sub =
    bestFinishSubtext && box?.count === 0 && box?.best_finish ? box.best_finish.display : help
  const body = (
    <>
      <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">{label}</p>
      <p className="mt-2 text-2xl font-semibold text-ink">{display}</p>
      {subtext && sub ? <p className="mt-1 text-xs text-ink-muted">{sub}</p> : null}
    </>
  )
  if (to) {
    return (
      <Link
        to={to}
        className="min-w-0 border border-rule bg-paper-deep p-4 transition hover:border-link/40 hover:bg-paper-raised"
      >
        {body}
      </Link>
    )
  }
  return <div className="min-w-0 border border-rule bg-paper-deep p-4">{body}</div>
}

/**
 * Compact labeled value for the team batting/pitching strip.
 */
function TeamStatCell({ label, value }) {
  return (
    <div className="min-w-0">
      <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-ink-faint">{label}</p>
      <p className="mt-1 text-lg font-semibold tabular-nums text-ink">{value}</p>
    </div>
  )
}

/**
 * Format a counting total with optional rate in parentheses.
 */
function formatCountWithPct(count, rate) {
  if (count == null) {
    return '—'
  }
  if (rate == null) {
    return formatNumber(count)
  }
  return `${formatNumber(count)} (${formatDecimal(rate * 100, 1)}%)`
}

/**
 * Team profile with roster and schedule page.
 */
function TeamDetail() {
  const { teamId } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const team = useJson(`/api/teams/${teamId}`, { deps: [teamId] })
  const profile = useJson(`/api/teams/${teamId}/profile`, { deps: [teamId] })
  const roster = useJson(`/api/teams/${teamId}/roster`, { deps: [teamId] })
  const schedule = useJson(`/api/teams/${teamId}/schedule?preview=1`, { deps: [teamId] })
  const stats = useJson(`/api/teams/${teamId}/stats`, { deps: [teamId] })
  const [retireForTeam, setRetireForTeam] = useState(teamId)
  const [retirePlayerId, setRetirePlayerId] = useState('')
  const [retireBusy, setRetireBusy] = useState(false)
  const [retireError, setRetireError] = useState('')
  const [retireNotice, setRetireNotice] = useState('')
  const [historyFilter, setHistoryFilter] = useState('all')
  if (retireForTeam !== teamId) {
    setRetireForTeam(teamId)
    setRetirePlayerId('')
    setRetireError('')
    setRetireNotice('')
  }
  const isNationalTeam = Boolean(team.data?.is_national)
  const timeline = useJson(`/api/teams/${teamId}/timeline`, { deps: [teamId] })
  const eloHistory = useJson(`/api/teams/${teamId}/elo-history`, {
    enabled: isNationalTeam,
    deps: [teamId, isNationalTeam],
  })
  const payrollBand = useJson(
    team.data && !team.data.is_national && teamId
      ? `/api/free-agency/payroll-band?team_id=${teamId}`
      : null,
    { deps: [teamId, team.data?.is_national] },
  )
  const statFilters = useMemo(
    () => parseStatFilters(searchParams, { defaults: { qualified: false, minPa: 0, minIp: 0 } }),
    [searchParams],
  )
  const filterState = useMemo(() => describeStatFilterState(statFilters), [statFilters])
  const showRate = (row, key, digits) => formatDecimal(parkAdjustedNumber(row, key, statFilters.parkAdjusted), digits)
  const showIndex = (row, key) => {
    const value = parkAdjustedNumber(row, key, statFilters.parkAdjusted)
    return value == null || value === '' ? '—' : String(value)
  }
  const battingLeaders = useMemo(
    () => filterStatLines(stats.data?.batting || [], statFilters, { side: 'batting' }),
    [stats.data, statFilters],
  )
  const pitchingLeaders = useMemo(
    () => filterStatLines(stats.data?.pitching || [], statFilters, { side: 'pitching' }),
    [stats.data, statFilters],
  )
  const mergedHistory = useMemo(() => {
    if (!profile.data) {
      return []
    }
    const leagueRows = (profile.data.league_history || []).map((row) => ({
      id: `league-${row.season}-${row.league_id || ''}`,
      season: row.season,
      event: 'League season',
      kind: 'league',
      category: 'league',
      wins: row.wins,
      losses: row.losses,
      win_pct: row.win_pct,
      placement: row.placement,
      movement: row.movement,
      almanac_path: row.almanac_path,
    }))
    const tournamentRows = (profile.data.tournament_history || []).map((row) => ({
      id: `tournament-${row.season}-${row.tournament_id || row.tournament_name}`,
      season: row.season,
      event: row.tournament_name,
      kind: row.category === 'league_playoffs' ? 'playoffs' : row.category === 'gac' ? 'gac' : 'cup',
      category: row.category,
      wins: null,
      losses: null,
      win_pct: null,
      placement: row.placement,
      movement: null,
      tournament_id: row.tournament_id,
      almanac_path: row.tournament_id ? `/almanac/tournament/${row.tournament_id}` : null,
    }))
    return [...leagueRows, ...tournamentRows].sort(
      (left, right) => Number(right.season || 0) - Number(left.season || 0),
    )
  }, [profile.data])
  const retireCandidates = profile.data?.retired_numbers?.candidates || []
  const selectedRetireId =
    retirePlayerId ||
    String(
      retireCandidates.find((candidate) => candidate.eligible)?.player_id ||
        retireCandidates[0]?.player_id ||
        '',
    )

  async function retireNumber(event) {
    event.preventDefault()
    if (!selectedRetireId) {
      setRetireError('Choose a player who has played for this franchise.')
      return
    }
    setRetireBusy(true)
    setRetireError('')
    setRetireNotice('')
    try {
      const result = await postJson(`/api/teams/${teamId}/retired-numbers`, {
        player_id: Number(selectedRetireId),
      })
      setRetireNotice(
        result.already_retired
          ? `${result.player_name} already has No. ${result.number} retired here.`
          : `Retired No. ${result.number} for ${result.player_name}.`,
      )
      profile.reload()
    } catch (actionError) {
      setRetireError(actionError?.message || 'Retirement was refused.')
    } finally {
      setRetireBusy(false)
    }
  }

  const authoredRivals = profile.data?.rivals?.items || []

  const isLoading = team.loading || profile.loading
  const error = team.error || profile.error

  if (isLoading && !team.data) {
    return <LoadingState label="Loading team dossier..." />
  }

  if (error) {
    return (
      <ErrorState
        error={error}
        onRetry={() => [team, profile, roster, schedule, stats].forEach((query) => query.reload())}
      />
    )
  }

  if (!team.data) {
    return <EmptyState title="Team missing" description="The requested team could not be found." />
  }

  if (profile.loading && !profile.data) {
    return <LoadingState label="Loading honors and history..." />
  }

  if (!profile.data?.header || !profile.data?.stat_boxes) {
    return (
      <ErrorState
        error={profile.error || new Error('Team profile data is unavailable. Try restarting the backend server.')}
        onRetry={() => profile.reload()}
      />
    )
  }

  const header = profile.data.header
  const boxes = profile.data.stat_boxes
  const isNational = profile.data.is_national
  const eloSummary = eloHistory.data?.summary || {}
  const teamTotals = stats.data?.team

  const recentGames = sortByDate(
    (schedule.data || []).filter((game) => game.status === 'final'),
    (game) => game.date,
    'desc',
  ).slice(0, 8)
  const upcomingGames = sortByDate(
    (schedule.data || []).filter((game) => game.status !== 'final'),
    (game) => game.date,
  ).slice(0, 8)

  const locationParts = isNational
    ? [header.city, header.country, header.nation_region || header.region].filter(Boolean)
    : [header.city, header.subleague_name, header.country, header.region].filter(Boolean)
  const countryHref = header.nation_id
    ? `/nations/${header.nation_id}`
    : header.country_team_id
      ? `/teams/${header.country_team_id}`
      : null

  return (
    <div className="space-y-6">
      <AuthoringNextStrip kind="team" actions={teamNextActions(teamId)} />
      {team.data.logo_missing ? (
        <StatusBanner
          tone="warning"
          title="Logo missing"
          message={
            isNational
              ? `No logo files found for ${team.data.name} under static/logos/nations/.`
              : `No logo files found for ${teamName(team.data)} under static/logos/teams/.`
          }
        />
      ) : null}

      <PageHeader
        showBack
        backFallback={isNational ? '/nations' : '/teams'}
        eyebrow={isNational ? 'National Team' : 'Team Detail'}
        title={teamName(header)}
        subtitle={
          isNational
            ? `${header.country || 'International'} national team — tournament history, honors, and roster.`
            : `${header.league?.name || 'Independent'} club profile with live roster, honors, and seasonal history.`
        }
        meta={[
          { label: 'Abbr', value: header.abbreviation, tone: 'accent' },
          {
            label: 'Record',
            value: `${formatRecord(boxes.current_record.wins, boxes.current_record.losses)} · ${formatWinPct(
              boxes.current_record.win_pct,
              { digits: 2, percent: true },
            )}`,
          },
          ...(header.country
            ? [
                {
                  label: 'Country',
                  value: header.country,
                  ...(countryHref ? { to: countryHref, title: `Open ${header.country}` } : {}),
                },
              ]
            : []),
          ...(isNational
            ? [{ label: 'Region', value: header.nation_region || header.region || '—' }]
            : [
                { label: 'League', value: header.league?.abbreviation || '—', tone: 'accent' },
                { label: 'Division', value: header.division_name || '—' },
              ]),
        ]}
        actions={
          <div className="flex flex-wrap gap-2">
            <EditButton to={`/teams/${teamId}/edit`} />
            {isNational && header.nation_id ? (
              <Link
                to={`/nations/${header.nation_id}`}
                className="inline-flex w-fit border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
              >
                Nation almanac
              </Link>
            ) : null}
            {header.league ? (
              <Link
                to={`/leagues/${header.league.id}`}
                className="inline-flex w-fit border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
              >
                Open league
              </Link>
            ) : null}
          </div>
        }
      />

      {team.data.ownership?.parent_team || (team.data.ownership?.owned_teams || []).length ? (
        <p className="text-sm text-ink">
          {team.data.ownership?.parent_team ? (
            <>
              Owned by{' '}
              <Link
                to={`/teams/${team.data.ownership.parent_team.id}`}
                className="font-semibold text-link hover:text-link-hover"
              >
                {team.data.ownership.parent_team.display_name}
              </Link>
              .{' '}
            </>
          ) : null}
          {(team.data.ownership?.owned_teams || []).length ? (
            <>
              Owns{' '}
              {(team.data.ownership.owned_teams || []).map((club, index) => (
                <span key={club.id}>
                  {index > 0 ? ', ' : null}
                  <Link to={`/teams/${club.id}`} className="font-semibold text-link hover:text-link-hover">
                    {club.display_name}
                  </Link>
                </span>
              ))}
              .
            </>
          ) : null}
        </p>
      ) : null}

      <div className="border border-rule bg-paper-raised p-5" style={getBrandPanelStyle(header)}>
        <div className="flex flex-col gap-5 lg:flex-row lg:items-start">
          <div className="flex flex-wrap items-center gap-3">
            {listLogoVariantSlots(header).map((slot) => (
              <LogoBadge
                key={slot.key}
                entity={header}
                size={slot.size}
                shape={slot.shape}
                logoPath={slot.path}
              />
            ))}
          </div>
          <div className="min-w-0 flex-1 space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <PillBadge label="Abbr" value={header.abbreviation} tone="accent" />
              {!isNational && header.league ? (
                <LeagueMark league={header.league} size="sm" showName link />
              ) : null}
              {isNational ? (
                <>
                  {header.city ? <PillBadge label="Capital" value={header.city} city /> : null}
                  <PillBadge label="Country" value={header.country || '—'} to={countryHref} />
                  <PillBadge label="Region" value={header.nation_region || header.region || '—'} />
                </>
              ) : (
                <>
                  {header.city ? <PillBadge label="City" value={header.city} city /> : null}
                  {header.subleague_name ? <PillBadge label="Subleague" value={header.subleague_name} /> : null}
                  {header.division_name ? <PillBadge label="Division" value={header.division_name} /> : null}
                  <PillBadge label="Country" value={header.country || '—'} to={countryHref} />
                  {header.league_region ? <PillBadge label="Region" value={header.league_region} /> : null}
                </>
              )}
            </div>
            {!isNational && locationParts.length ? (
              <p className="text-sm">
                {locationParts.map((part, index) => {
                  const isCountry = part === header.country && countryHref
                  const isCity = part === header.city
                  return (
                    <span key={`${part}-${index}`}>
                      {index > 0 ? ' · ' : null}
                      {isCountry ? (
                        <Link to={countryHref} className="text-link hover:text-link-hover">
                          {part}
                        </Link>
                      ) : isCity ? (
                        <CityText>{part}</CityText>
                      ) : (
                        <span className="text-ink-muted">{part}</span>
                      )}
                    </span>
                  )
                })}
              </p>
            ) : null}
            {!isNational ? (
              <div className="grid gap-3 sm:grid-cols-2">
              <div className="border border-rule bg-paper-deep px-4 py-3">
                <p className="text-xs font-semibold uppercase tracking-[0.2em] text-ink-faint">Rivals</p>
                <p className="mt-1 text-xs text-ink-muted">
                  Commissioner-authored pairs. The sim does not name rivals from results.
                </p>
                {authoredRivals.length ? (
                  <ul className="mt-3 space-y-2">
                    {authoredRivals.map((rival) => (
                      <li key={rival.pair_id}>
                        <Link
                          to={`/teams/${rival.team_id}`}
                          className="text-sm font-semibold text-link hover:text-link-hover"
                        >
                          {teamName(rival)}
                        </Link>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="mt-3 text-sm text-ink-muted">No authored rival.</p>
                )}
              </div>
              {!isNational && team.data.ballpark ? (
              <div className="border border-rule bg-paper-deep px-4 py-3">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-[0.2em] text-ink-faint">
                    {(team.data.ballparks || []).length > 1 ? 'Home parks' : 'Home park'}
                  </p>
                  {(team.data.ballparks || []).length > 1 ? (
                    <div className="flex flex-wrap gap-x-3 gap-y-1">
                      {team.data.ballparks.map((park) =>
                        park.id ? (
                          <Link
                            key={park.id}
                            to={`/parks/${park.id}`}
                            className="text-sm font-semibold text-link hover:text-link-hover"
                          >
                            {park.name}
                            {park.city ? ` (${park.city})` : ''}
                          </Link>
                        ) : null,
                      )}
                    </div>
                  ) : team.data.ballpark.id ? (
                    <Link
                      to={`/parks/${team.data.ballpark.id}`}
                      className="text-sm font-semibold text-link hover:text-link-hover"
                    >
                      {team.data.ballpark.name}
                    </Link>
                  ) : (
                    <span className="text-sm font-semibold text-ink">{team.data.ballpark.name}</span>
                  )}
                </div>
                <p className="mt-2 text-xs text-ink-muted">
                  Factors are 100 = average. Altitude {team.data.ballpark.altitude_factor ?? 100} is an extra engine factor
                  {team.data.ballpark.altitude_ft ? ` (${Number(team.data.ballpark.altitude_ft).toLocaleString()} ft)` : ''}.
                  {team.data.ballpark.capacity
                    ? ` Capacity ${Number(team.data.ballpark.capacity).toLocaleString()} is atmosphere only.`
                    : ' Capacity is atmosphere only when listed.'}
                </p>
                <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-5">
                  {[
                    ['HR', team.data.ballpark.park_factors?.hr],
                    ['2B', team.data.ballpark.park_factors?.double],
                    ['3B', team.data.ballpark.park_factors?.triple],
                    ['1B', team.data.ballpark.park_factors?.single],
                    ['Contact', team.data.ballpark.park_factors?.contact],
                  ].map(([label, value]) => (
                    <div key={label}>
                      <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-ink-faint">{label}</p>
                      <p className="mt-0.5 text-base font-semibold tabular-nums text-ink">{value ?? '—'}</p>
                    </div>
                  ))}
                </div>
              </div>
              ) : null}
              </div>
            ) : null}
            {isNational && header.city ? (
              <p className="text-sm">
                {[header.city, header.country, header.nation_region || header.region]
                  .filter(Boolean)
                  .map((part, index) => {
                    const isCountry = part === header.country && countryHref
                    const isCity = part === header.city
                    return (
                      <span key={`${part}-${index}`}>
                        {index > 0 ? ' · ' : null}
                        {isCountry ? (
                          <Link to={countryHref} className="text-link hover:text-link-hover">
                            {part}
                          </Link>
                        ) : isCity ? (
                          <CityText>{part}</CityText>
                        ) : (
                          <span className="text-ink-muted">{part}</span>
                        )}
                      </span>
                    )
                  })}
              </p>
            ) : null}
            {isNational ? (
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <StatBox
                  label="Current W-L"
                  box={{
                    display: formatRecord(boxes.current_record.wins, boxes.current_record.losses),
                  }}
                  help={`${formatWinPct(boxes.current_record.win_pct)} this season`}
                />
                <StatBox
                  label="All-time W-L"
                  box={{
                    display: formatRecord(boxes.career_record.wins, boxes.career_record.losses),
                  }}
                  help={`${formatWinPct(boxes.career_record.win_pct)} · ${boxes.career_record.seasons} seasons`}
                />
                <StatBox
                  label="Last championship"
                  box={boxes.last_championship || { display: '—' }}
                  help={boxes.last_championship?.season ? `Season ${boxes.last_championship.season}` : 'No titles yet'}
                />
                  <StatBox label="Tournaments entered" box={{ display: String(boxes.tournaments_entered) }} />
                  <StatBox label="Regional cups" box={boxes.regional_cups} />
                  <StatBox label="World Cup" box={boxes.world_cup_titles} />
                  <StatBox label="WBC" box={boxes.wbc_titles} />
                  <StatBox label="Intl titles" box={boxes.international_titles} />
                  <StatBox label="Total trophies" box={boxes.total_trophies} />
              </div>
            ) : (
              <div className="space-y-3">
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <StatBox
                    label="Current event W-L"
                    box={{
                      display: `${formatRecord(
                        boxes.current_event_record.wins,
                        boxes.current_event_record.losses,
                      )} · ${formatWinPct(boxes.current_event_record.win_pct, {
                        digits: 2,
                        percent: true,
                      })}`,
                    }}
                    subtext={false}
                  />
                  <StatBox
                    label="Current year W-L"
                    box={{
                      display: `${formatRecord(
                        boxes.current_year_record.wins,
                        boxes.current_year_record.losses,
                      )} · ${formatWinPct(boxes.current_year_record.win_pct, {
                        digits: 2,
                        percent: true,
                      })}`,
                    }}
                    subtext={false}
                  />
                  <StatBox
                    label="All-time W-L"
                    box={{
                      display: `${formatRecord(
                        boxes.all_time_record.wins,
                        boxes.all_time_record.losses,
                      )} · ${formatWinPct(boxes.all_time_record.win_pct, {
                        digits: 2,
                        percent: true,
                      })}`,
                    }}
                    subtext={false}
                  />
                  <StatBox
                    label="All-time non-league W-L"
                    box={{
                      display: `${formatRecord(
                        boxes.nonleague_record.wins,
                        boxes.nonleague_record.losses,
                      )} · ${formatWinPct(boxes.nonleague_record.win_pct, {
                        digits: 2,
                        percent: true,
                      })}`,
                    }}
                    subtext={false}
                  />
                </div>
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <StatBox label="Cup championships" box={boxes.cup_championships} help="Cup / international tournament wins" />
                  <StatBox label="Last cup championship" box={boxes.last_cup_title} help="Most recent cup title" />
                  {boxes.last_cup_results?.map((result, index) => (
                    <StatBox
                      key={`${result.season}-${result.name}-${index}`}
                      label={`Cup result ${index + 1}`}
                      box={{
                        display: result.placement || '—',
                        count: result.season,
                      }}
                      help={`${result.name} · Season ${result.season}`}
                    />
                  ))}
                </div>
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <StatBox label="Playoff appearances" box={boxes.playoff_appearances} />
                  <StatBox label="Division titles" box={boxes.division_titles} />
                  <StatBox
                    label="League titles"
                    box={boxes.league_titles}
                    help="League Table Championships"
                    bestFinishSubtext={false}
                  />
                  <StatBox
                    label="Playoff titles"
                    box={boxes.playoff_titles}
                    help="League Playoff Championships"
                    bestFinishSubtext={false}
                  />
                </div>
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <StatBox label="GAC appearance" box={boxes.gac_appearance} help="Streak or last appearance" />
                  <StatBox label="GAC appearances" box={boxes.gac_appearances} help="All-time appearances" />
                  <StatBox label="GAC titles" box={boxes.gac_titles} subtext={false} />
                  <StatBox label="Total trophies" box={boxes.total_trophies} help="League table, playoffs, cups, GAC" />
                </div>
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <StatBox label="Current power" box={boxes.power} help="Club power rating" />
                  <StatBox label="Current power rank" box={boxes.power_rank} help="Global club rank" />
                  <StatBox label="Best power rank" box={boxes.power_best_rank} help="Rank | Elo" />
                  <StatBox label="Worst power rank" box={boxes.power_worst_rank} help="Rank | Elo" />
                </div>
              </div>
            )}
            {isNational ? (
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <StatBox
                  label="Current Elo"
                  box={{
                    display:
                      eloSummary.current_rating != null ? String(Math.round(eloSummary.current_rating)) : '—',
                  }}
                />
                <StatBox
                  label="Current Rank"
                  box={{
                    display: eloSummary.current_rank ? `#${eloSummary.current_rank}` : '—',
                  }}
                />
                <StatBox
                  label="Max Elo"
                  box={{
                    display: eloSummary.max_rating != null ? String(Math.round(eloSummary.max_rating)) : '—',
                  }}
                />
                <StatBox
                  label="Min Elo"
                  box={{
                    display: eloSummary.min_rating != null ? String(Math.round(eloSummary.min_rating)) : '—',
                  }}
                />
                {profile.data.big_xii ? (
                  <>
                    <StatBox
                      label="Big XII"
                      box={{
                        display: profile.data.big_xii.current?.short_label || '—',
                      }}
                      help="Current table"
                      to={profile.data.big_xii.family_href || BIG_XII_FAMILY_HREF}
                    />
                    <StatBox
                      label="Big XII max"
                      box={{
                        display: profile.data.big_xii.max?.short_label || '—',
                      }}
                      help="Best table reached"
                      to={profile.data.big_xii.family_href || BIG_XII_FAMILY_HREF}
                    />
                  </>
                ) : null}
                <StatBox
                  label="Worst Rank"
                  box={{
                    display: eloSummary.worst_rank ? `#${eloSummary.worst_rank}` : '—',
                  }}
                  help="Highest rank number (worst)"
                />
                <StatBox
                  label="Best Rank"
                  box={{
                    display: eloSummary.best_rank ? `#${eloSummary.best_rank}` : '—',
                  }}
                  help="Lowest rank number (best)"
                />
              </div>
            ) : null}
          </div>
        </div>
      </div>

      {!isNational ? (
        <Panel
          title="Advisory payroll band"
          subtitle="SIM-515 placeholder from league prestige. Advisory only — does not block offers or track real payroll."
        >
          {payrollBand.loading && !payrollBand.data ? (
            <LoadingState label="Loading payroll band..." />
          ) : payrollBand.error ? (
            <ErrorState error={payrollBand.error} onRetry={() => payrollBand.reload()} />
          ) : payrollBand.data ? (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 text-sm text-ink">
              <div className="border border-rule bg-paper-raised px-3 py-2">
                <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-muted">Band</p>
                <p className="mt-1 text-lg font-semibold capitalize">{payrollBand.data.payroll_band}</p>
              </div>
              <div className="border border-rule bg-paper-raised px-3 py-2">
                <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-muted">League prestige</p>
                <p className="mt-1 text-lg font-semibold tabular-nums">{payrollBand.data.prestige}</p>
              </div>
              <div className="border border-rule bg-paper-raised px-3 py-2">
                <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-muted">Payroll range</p>
                <p className="mt-1 font-semibold tabular-nums">
                  {formatContractMoney(payrollBand.data.min_payroll)}–{formatContractMoney(payrollBand.data.max_payroll)}
                </p>
              </div>
              <div className="border border-rule bg-paper-raised px-3 py-2">
                <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-muted">Max AAV / offered</p>
                <p className="mt-1 font-semibold tabular-nums">
                  {formatContractMoney(payrollBand.data.max_aav)} / {formatContractMoney(payrollBand.data.offered_aav)}
                </p>
              </div>
            </div>
          ) : (
            <p className="text-sm text-ink-muted">Payroll band unavailable for this club.</p>
          )}
        </Panel>
      ) : null}

      <Panel
        title="Season Timeline"
        subtitle={
          isNational
            ? 'Season-by-season playoff / GAC / tournament placement and XII table tier — logos on every season marker.'
            : 'Season-by-season league games back, playoff / GAC / tournament placement — club logos on every season marker.'
        }
      >
        {timeline.loading && !timeline.data ? (
          <LoadingState label="Loading season timeline..." />
        ) : timeline.error ? (
          <ErrorState error={timeline.error} onRetry={() => timeline.reload()} />
        ) : (
          <SeasonTimelineChart timeline={timeline.data} loading={timeline.loading} />
        )}
      </Panel>

      {!isNational ? (
        <Panel
          title="Franchise & Tournament History"
          subtitle="League seasons and tournament placements in one filterable history."
        >
          <div className="mb-3 flex flex-wrap items-center gap-2">
            {[
              ['all', 'All'],
              ['league', 'League'],
              ['cup', 'Cups'],
              ['gac', 'GAC'],
              ['playoffs', 'Playoffs'],
            ].map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setHistoryFilter(value)}
                className={[
                  'border px-3 py-1.5 text-xs font-semibold uppercase tracking-[0.14em]',
                  historyFilter === value
                    ? 'border-link bg-link/10 text-link'
                    : 'border-rule bg-paper-deep text-ink-muted hover:border-rule-strong',
                ].join(' ')}
              >
                {label}
              </button>
            ))}
          </div>
          <DataTable
            rows={mergedHistory.filter((row) => historyFilter === 'all' || row.kind === historyFilter)}
            emptyText="No matching franchise or tournament history."
            sortable
            filterable
            filterPlaceholder="Filter history..."
            defaultSort={{ key: 'season', direction: 'desc' }}
            columns={[
              { key: 'season', header: 'Season' },
              {
                key: 'event',
                header: 'Event',
                render: (row) =>
                  row.tournament_id ? (
                    <Link to={`/tournaments/${row.tournament_id}`} className="font-semibold text-link hover:text-link-hover">
                      {row.event}
                    </Link>
                  ) : (
                    row.event
                  ),
              },
              { key: 'kind', header: 'Type', render: (row) => row.kind || '—' },
              { key: 'wins', header: 'W', render: (row) => row.wins ?? '—' },
              { key: 'losses', header: 'L', render: (row) => row.losses ?? '—' },
              {
                key: 'win_pct',
                header: 'Pct',
                render: (row) => (row.win_pct == null ? '—' : formatWinPct(row.win_pct)),
              },
              { key: 'placement', header: 'Result', render: (row) => row.placement || '—' },
              { key: 'movement', header: 'Movement', render: (row) => row.movement || '—' },
              {
                key: 'almanac_path',
                header: 'Almanac',
                sortable: false,
                render: (row) =>
                  row.almanac_path ? (
                    <Link to={row.almanac_path} className="font-semibold text-link hover:text-link-hover">
                      Open
                    </Link>
                  ) : (
                    '—'
                  ),
              },
            ]}
          />
        </Panel>
      ) : null}

      <div className="grid items-start gap-6 xl:grid-cols-2">
        {!isNational && profile.data.franchise_events?.length ? (
          <Panel title="Franchise Timeline" subtitle="Expansion, relocation, and realignment — same franchise id.">
            <DataTable
              rows={profile.data.franchise_events}
              emptyText="No franchise map events."
              columns={franchiseEventTableColumns({ includeFranchise: false })}
            />
          </Panel>
        ) : null}
        {isNational && profile.data.tournament_history?.length ? (
          <Panel title="Tournament History" subtitle="International and postseason placements by season.">
            <DataTable
              rows={profile.data.tournament_history}
              emptyText="No tournament history."
              sortable
              defaultSort={{ key: 'season', direction: 'desc' }}
              columns={[
                { key: 'season', header: 'Season' },
                { key: 'tournament_name', header: 'Event' },
                { key: 'placement', header: 'Result' },
                { key: 'category', header: 'Type', render: (row) => row.category?.replace(/_/g, ' ') || '—' },
              ]}
            />
          </Panel>
        ) : null}

      </div>

      {!isNational ? (
        <div className="grid items-start gap-6 xl:grid-cols-3">
          <Panel title="Awards" subtitle="Season honors won by players on this franchise.">
            <DataTable
              rows={profile.data.awards || []}
              emptyText="No awards logged for this club yet."
              columns={[
                { key: 'season', header: 'Season' },
                {
                  key: 'award_label',
                  header: 'Award',
                  render: (row) => row.award_label || row.award_type,
                },
                {
                  key: 'player_name',
                  header: 'Player',
                  render: (row) =>
                    row.player_id ? (
                      <Link to={`/players/${row.player_id}`} className="font-semibold text-link hover:text-link-hover">
                        {row.player_name}
                      </Link>
                    ) : (
                      row.player_name || '—'
                    ),
                },
              ]}
            />
          </Panel>
          <Panel title="Hall of Fame" subtitle="Inductees who played for this franchise.">
            <DataTable
              rows={profile.data.hall_of_fame || []}
              emptyText="No Hall of Fame inductees from this club yet."
              columns={[
                {
                  key: 'player_name',
                  header: 'Player',
                  render: (row) =>
                    row.player_id ? (
                      <Link to={`/hof/players/${row.player_id}`} className="font-semibold text-link hover:text-link-hover">
                        {row.player_name}
                      </Link>
                    ) : (
                      row.player_name || '—'
                    ),
                },
                { key: 'class_season', header: 'Class' },
                { key: 'position', header: 'Pos' },
              ]}
            />
          </Panel>
          <Panel title="Retired Numbers" subtitle="Honors stay with this franchise, including after a relocation.">
            {(profile.data.retired_numbers?.items || []).length ? (
              <DataTable
                rows={profile.data.retired_numbers.items}
                emptyText="No numbers have been retired for this franchise."
                columns={[
                  { key: 'number', header: '#' },
                  {
                    key: 'player_name',
                    header: 'Player',
                    render: (row) =>
                      row.player_id ? (
                        <Link to={`/players/${row.player_id}`} className="font-semibold text-link hover:text-link-hover">
                          {row.player_name}
                        </Link>
                      ) : (
                        row.player_name || '—'
                      ),
                  },
                  { key: 'season', header: 'Year' },
                ]}
              />
            ) : (
              <p className="text-sm text-ink-muted">No numbers have been retired for this franchise.</p>
            )}
            <form className="mt-4 space-y-3 border-t border-rule pt-4" onSubmit={retireNumber}>
              <label className="block text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
                Retire a player's number
                <select
                  aria-label="Player to retire"
                  value={selectedRetireId}
                  onChange={(event) => {
                    setRetirePlayerId(event.target.value)
                    setRetireError('')
                    setRetireNotice('')
                  }}
                  className="mt-1 w-full border border-rule bg-paper-deep px-2 py-2 text-sm font-normal normal-case tracking-normal text-ink"
                >
                  {retireCandidates.length ? (
                    retireCandidates.map((candidate) => (
                      <option key={candidate.player_id} value={String(candidate.player_id)}>
                        {candidate.player_name} — {candidate.years} season{candidate.years === 1 ? '' : 's'} — #
                        {candidate.most_worn_number}
                        {candidate.eligible ? '' : ' — under 5 seasons'}
                      </option>
                    ))
                  ) : (
                    <option value="">No players have logged a season here</option>
                  )}
                </select>
              </label>
              <p className="text-xs text-ink-muted">
                Stores the number they wore most for this club. Requires 5 or more seasons here.
              </p>
              {retireError ? <StatusBanner tone="error" title="Retirement refused" message={retireError} /> : null}
              {retireNotice ? <StatusBanner tone="success" title="Retired number" message={retireNotice} /> : null}
              <ActionButton type="submit" tone="accent" disabled={retireBusy || !selectedRetireId}>
                {retireBusy ? 'Retiring…' : 'Retire number'}
              </ActionButton>
            </form>
          </Panel>
        </div>
      ) : null}

      {profile.data.trophy_case?.length ? (
        <Panel title="Trophy Case" subtitle="Championships and major tournament wins.">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {profile.data.trophy_case.map((trophy) => (
              <div
                key={`${trophy.season}-${trophy.tournament_id ?? trophy.category}`}
                className="flex min-h-64 flex-col items-center border border-warning/30 bg-warning-soft p-4 text-center"
              >
                <img
                  src={resolveAssetUrl(trophy.image_path)}
                  alt=""
                  className="h-36 w-full object-contain drop-shadow-[0_10px_18px_rgba(251,191,36,0.18)]"
                />
                <p className="mt-3 text-xs font-semibold uppercase tracking-[0.2em] text-warning">
                  {trophy.season}
                </p>
                <p className="mt-2 font-semibold text-ink">
                  {trophy.tournament_id ? (
                    <EntityLink type="tournament" id={trophy.tournament_id} className="text-ink hover:text-link-hover">
                      {trophy.name}
                    </EntityLink>
                  ) : (
                    trophy.name
                  )}
                </p>
                <p className="mt-1 text-xs text-warning">{trophy.category.replace(/_/g, ' ')}</p>
              </div>
            ))}
          </div>
        </Panel>
      ) : null}

      {isNational ? (
        <Panel
          title="International Elo"
          subtitle="Elo updates after every international game. Global rank snapshots after each calendar phase."
        >
          <EloHistoryChart history={eloHistory.data} />
        </Panel>
      ) : null}

      {teamTotals ? (
        <Panel
          title="Team Stats"
          subtitle={`${stats.data?.season ?? 'Season'} batting and pitching totals.`}
        >
          <div className="grid gap-6 lg:grid-cols-2">
            <div className="space-y-3">
              <p className="text-xs font-semibold uppercase tracking-[0.2em] text-ink-muted">Hitting</p>
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                <TeamStatCell label="Runs" value={formatNumber(teamTotals.runs)} />
                <TeamStatCell label="HR" value={formatNumber(teamTotals.hr)} />
                <TeamStatCell label="Hits" value={formatNumber(teamTotals.hits)} />
                <TeamStatCell label="AVG" value={formatDecimal(teamTotals.avg, 3)} />
                <TeamStatCell label="OBP" value={formatDecimal(teamTotals.obp, 3)} />
                <TeamStatCell label="SLG" value={formatDecimal(teamTotals.slg, 3)} />
              </div>
            </div>
            <div className="space-y-3">
              <p className="text-xs font-semibold uppercase tracking-[0.2em] text-ink-muted">Pitching</p>
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                <TeamStatCell label="ERA" value={formatDecimal(teamTotals.era, 2)} />
                <TeamStatCell label="K" value={formatCountWithPct(teamTotals.so, teamTotals.k_pct)} />
                <TeamStatCell label="WHIP" value={formatDecimal(teamTotals.whip, 2)} />
                <TeamStatCell label="BB" value={formatCountWithPct(teamTotals.bb, teamTotals.bb_pct)} />
                <TeamStatCell label="R Allowed" value={formatNumber(teamTotals.runs_allowed)} />
              </div>
            </div>
          </div>
        </Panel>
      ) : null}

      <Panel title="Roster" subtitle="Sortable roster grid with core player attributes.">
        <DataTable
          rows={roster.data || []}
          emptyText="No roster records found."
          sortable
          defaultSort={{ key: 'overall', direction: 'desc' }}
          columns={[
            {
              key: 'name',
              header: 'Player',
              render: (row) => (
                <div>
                  <Link to={`/players/${row.id}`} className="font-semibold text-link hover:text-link-hover">
                    {row.name}
                  </Link>
                  <p className="text-xs uppercase tracking-[0.18em] text-ink-faint">
                    {row.bats}/{row.throws}
                  </p>
                </div>
              ),
            },
            { key: 'position', header: 'Pos' },
            { key: 'age', header: 'Age' },
            {
              key: 'overall',
              header: 'Overall',
              sortAccessor: (row) => row.skills?.overall ?? -1,
              render: (row) => row.skills?.overall ?? '-',
            },
          ]}
        />
      </Panel>

      <StatFilters
        filters={statFilters}
        onChange={(next) => {
          const params = new URLSearchParams(searchParams)
          writeStatFiltersToParams(params, next)
          setSearchParams(params)
        }}
        showCompetition={false}
        side="both"
      />

      <div className="grid items-start gap-6 xl:grid-cols-2">
        <Panel title="Batting Leaders" subtitle={isNational ? "Best offensive lines in national tournaments." : "Best offensive lines for this club."}>
          <DataTable
            rows={filterState.ok ? battingLeaders : []}
            emptyText={
              !filterState.ok ? filterState.message : 'No batting stats recorded.'
            }
            columns={[
              {
                key: 'player_name',
                header: 'Player',
                render: (row) => (
                  <Link to={`/players/${row.player_id}`} className="font-semibold text-link hover:text-link-hover">
                    {row.player_name}
                  </Link>
                ),
              },
              { key: 'avg', header: 'AVG', render: (row) => showRate(row, 'avg', 3) },
              { key: 'doubles', header: '2B' },
              { key: 'hr', header: 'HR' },
              { key: 'rbi', header: 'RBI' },
              { key: 'ops_plus', header: 'OPS+', render: (row) => showIndex(row, 'ops_plus') },
              { key: 'woba', header: 'wOBA', render: (row) => showRate(row, 'woba', 3) },
              { key: 'babip', header: 'BABIP', render: (row) => showRate(row, 'babip', 3) },
            ]}
          />
        </Panel>

        <Panel title="Pitching Leaders" subtitle={isNational ? "Best run prevention in national tournaments." : "Best run prevention and strikeout lines."}>
          <DataTable
            rows={filterState.ok ? pitchingLeaders : []}
            emptyText={
              !filterState.ok ? filterState.message : 'No pitching stats recorded.'
            }
            columns={[
              {
                key: 'player_name',
                header: 'Pitcher',
                render: (row) => (
                  <Link to={`/players/${row.player_id}`} className="font-semibold text-link hover:text-link-hover">
                    {row.player_name}
                  </Link>
                ),
              },
              { key: 'era', header: 'ERA', render: (row) => showRate(row, 'era', 2) },
              { key: 'whip', header: 'WHIP', render: (row) => showRate(row, 'whip', 2) },
              { key: 'so', header: 'SO' },
              { key: 'h', header: 'H' },
              { key: 'hr_allowed', header: 'HR' },
              { key: 'era_plus', header: 'ERA+', render: (row) => showIndex(row, 'era_plus') },
            ]}
          />
        </Panel>
      </div>

      <div className="grid items-start gap-6 xl:grid-cols-2">
        <Panel title="Recent Results" subtitle="Most recent completed games.">
          <DataTable
            rows={recentGames}
            emptyText="No recent games found."
            columns={[
              {
                key: 'matchup',
                header: 'Game',
                render: (row) => (
                  <MatchupMark
                    awayTeam={row.away_team}
                    homeTeam={row.home_team}
                    gameId={row.id}
                    score={`${row.away_score} - ${row.home_score}`}
                  />
                ),
              },
              { key: 'date', header: 'Day', render: (row) => formatSimWhen(row) },
            ]}
          />
        </Panel>

        <Panel title="Upcoming Schedule" subtitle="Next scheduled days.">
          <DataTable
            rows={upcomingGames}
            emptyText="No upcoming games found."
            columns={[
              {
                key: 'matchup',
                header: 'Game',
                render: (row) => (
                  <MatchupMark awayTeam={row.away_team} homeTeam={row.home_team} gameId={row.id} />
                ),
              },
              { key: 'date', header: 'Day', render: (row) => formatSimWhen(row) },
              { key: 'status', header: 'Status', render: (row) => <PillBadge value={row.status} /> },
            ]}
          />
        </Panel>
      </div>
    </div>
  )
}

export default TeamDetail
