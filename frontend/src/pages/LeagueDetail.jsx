/*
 * FILE GUIDE — LeagueDetail.jsx
 * What this is: Single league hub — standings, wins chart, season timeline, stats, schedule.
 * What the user sees: Full league profile for selected league and season.
 * API endpoints: GET /api/leagues/:id/hub, timeline, schedule, history standings
 *
 * Season picker binds to ?season= only (History handoff). Changing the year
 * never POSTs to sim endpoints or advances CurrentSeasonState (SIM-256).
 * Full yearbook archive remains Almanac (SIM-233).
 * SIM-430: city shows under club name in standings; no separate Teams panel.
 */
// --- Section: Imports ---
import { useEffect, useState } from 'react'
import { useParams, useSearchParams, Link } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel, StatGrid } from '../components/AppSection.jsx'
import AuthoringNextStrip from '../components/AuthoringNextStrip.jsx'
import CityText from '../components/CityText.jsx'
import DataTable from '../components/DataTable.jsx'
import EditButton from '../components/EditButton.jsx'
import EntityLink from '../components/EntityLink.jsx'
import LogoBadge from '../components/LogoBadge.jsx'
import MatchupMark from '../components/MatchupMark.jsx'
import StandingsGroupToggle from '../components/StandingsGroupToggle.jsx'
import StandingsGroupView from '../components/StandingsGroupView.jsx'
import SeasonFilter from '../components/SeasonFilter.jsx'
import SeasonTimelineChart from '../components/SeasonTimelineChart.jsx'
import TeamMark from '../components/TeamMark.jsx'
import PillBadge from '../components/PillBadge.jsx'
import WinsByGameChart from '../components/WinsByGameChart.jsx'
import { useJson } from '../lib/api.js'
import {
  formatDecimal,
  formatRecord,
  formatSimWhen,
  statusLabel,
  teamName,
} from '../lib/format.js'
import { listLogoVariantSlots } from '../lib/logoUsage.js'
import { isHistoricalSeason, nextSeasonSearchParams, useSeasonSelection } from '../lib/season.js'
import { STANDINGS_STAT_COLUMNS, STANDINGS_WIN_PCT_COLUMN } from '../lib/standingsColumns.jsx'
import {
  detectStandingsFeatures,
  formatClubNameWithSpot,
  getAvailableGroupModes,
  normalizeStandingsGroup,
} from '../lib/standings.js'
import { leagueNextActions } from '../lib/authoringNext.js'

/**
 * One-line structure caption: every subleague and division name (no team counts).
 */
function formatStructureCaption(divisionsPayload) {
  const subleagues = divisionsPayload?.subleagues || []
  const divisions = divisionsPayload?.divisions || []
  if (!subleagues.length && !divisions.length) {
    return null
  }

  const names = []
  const seen = new Set()
  const pushName = (name) => {
    const trimmed = String(name || '').trim()
    if (!trimmed || seen.has(trimmed)) {
      return
    }
    seen.add(trimmed)
    names.push(trimmed)
  }

  if (subleagues.length) {
    for (const subleague of subleagues) {
      pushName(subleague.name)
      for (const division of divisions.filter((row) => row.subleague_id === subleague.id)) {
        pushName(division.name)
      }
    }
    for (const division of divisions) {
      if (!subleagues.some((subleague) => subleague.id === division.subleague_id)) {
        pushName(division.subleague_name)
        pushName(division.name)
      }
    }
  } else {
    for (const division of divisions) {
      pushName(division.subleague_name)
      pushName(division.name)
    }
  }

  return names.length ? names.join(' · ') : null
}

/** City under club name for historical TeamMark cells (live columns use standingsColumns). */
function ClubCitySecondary({ city }) {
  if (!city) {
    return null
  }
  return (
    <CityText as="div" className="text-xs font-normal" title={city}>
      {city}
    </CityText>
  )
}

/**
 * Historical club column: city under TeamMark. Live STANDINGS_STAT_COLUMNS already include city.
 */
function withCityUnderClubName(columns) {
  return columns.map((column) => {
    if (column.key !== 'name' && column.key !== 'team') {
      return column
    }
    // Live `name` column already renders city via ClubNameCell — avoid doubling.
    if (column.key === 'name') {
      return column
    }
    const baseRender = column.render
    return {
      ...column,
      render: (row) => (
        <div className="min-w-0">
          {baseRender ? baseRender(row) : null}
          <ClubCitySecondary city={row.city} />
        </div>
      ),
    }
  })
}

/**
 * Map Team Info.
 */
function mapTeamInfo(standingsRows = []) {
  return standingsRows.reduce((lookup, row) => {
    lookup[row.id] = {
      abbreviation: row.abbreviation || row.team_abbreviation || null,
      name: row.team_name || teamName(row),
    }
    return lookup
  }, {})
}

/**
 * League detail with standings and stats page.
 */
function LeagueDetail() {
  const { leagueId } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const { season: viewSeason, availableYears, seasonState } = useSeasonSelection()
  const currentSeason = seasonState.data?.season
  const isHistorical = isHistoricalSeason(viewSeason, currentSeason)

  function setViewSeason(value) {
    // URL-only: never call sim advance / season-state mutations from this picker.
    setSearchParams(nextSeasonSearchParams(searchParams, value, currentSeason))
  }

  // One composite call covers the current-season office; history only swaps standings.
  const hub = useJson(`/api/leagues/${leagueId}/hub`, { deps: [leagueId] })
  const timeline = useJson(`/api/leagues/${leagueId}/timeline`, { deps: [leagueId] })
  const historicalStandings = useJson(
    isHistorical ? `/api/history/standings/${viewSeason}?league=${leagueId}` : null,
    { enabled: isHistorical, deps: [leagueId, viewSeason, isHistorical] },
  )
  const league = { data: hub.data?.league, reload: hub.reload }
  const standings = {
    data: isHistorical ? historicalStandings.data : hub.data?.standings,
    reload: isHistorical ? historicalStandings.reload : hub.reload,
  }
  const hasDivisionRecords = (standings.data || []).some((row) => row.division_record)
  const stats = { data: hub.data?.stats }
  const schedule = { data: hub.data?.schedule }
  const divisions = { data: hub.data?.divisions }
  const rules = { data: hub.data?.relegation_rules || [] }
  const fullSchedule = useJson(
    !isHistorical && viewSeason ? `/api/leagues/${leagueId}/schedule?season=${viewSeason}` : null,
    {
      enabled: Boolean(!isHistorical && viewSeason),
      deps: [leagueId, isHistorical, viewSeason],
    },
  )
  const groupMode = normalizeStandingsGroup(searchParams.get('group'), {
    ...detectStandingsFeatures(rules.data),
    scopedToLeague: true,
  })
  const [standingsFocus, setStandingsFocus] = useState(0)

  useEffect(() => {
    if (!standingsFocus) return
    document.getElementById('league-standings')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [standingsFocus])

  const isLoading = seasonState.loading || hub.loading || (isHistorical && historicalStandings.loading)
  const error = seasonState.error || hub.error || historicalStandings.error

  if (isLoading && !league.data) {
    return <LoadingState label="Loading league office..." />
  }

  if (error) {
    return (
      <ErrorState
        error={error}
        onRetry={() =>
          [hub, historicalStandings, seasonState, fullSchedule].forEach((query) => query.reload?.())
        }
      />
    )
  }

  if (!league.data) {
    return <EmptyState title="League missing" description="The requested league could not be found." />
  }

  const structureCaption = formatStructureCaption(divisions.data)
  const teamInfoById = mapTeamInfo(standings.data || [])
  const standingsFeatures = detectStandingsFeatures(rules.data || [])
  const standingsGroupModes = getAvailableGroupModes({ ...standingsFeatures, scopedToLeague: true })
  const completedGames = (schedule.data || []).filter((game) => game.status === 'final').slice(-8).reverse()
  const upcomingGames = (schedule.data || []).filter((game) => game.status !== 'final').slice(0, 8)
  const standingsColumns = withCityUnderClubName(
    isHistorical
      ? [
          {
            key: 'team',
            header: 'Club',
            sortable: false,
            render: (row) => (
              <span className="inline-flex min-w-0 items-center">
                <TeamMark
                  team={{ ...row, name: formatClubNameWithSpot(row) }}
                  size="sm"
                  showName
                  link
                  brandLabel
                  labelClassName="font-semibold"
                />
              </span>
            ),
          },
          { key: 'record', header: 'Record', render: (row) => formatRecord(row.wins, row.losses) },
          STANDINGS_WIN_PCT_COLUMN,
          { key: 'final_standing', header: 'Finish' },
          { key: 'movement', header: 'Movement', render: (row) => row.movement || '—' },
        ]
      : STANDINGS_STAT_COLUMNS,
  )

  return (
    <div className="min-w-0 space-y-6">
      <AuthoringNextStrip
        kind="league"
        actions={leagueNextActions(leagueId)}
        onScrollTo={() => setStandingsFocus((value) => value + 1)}
      />
      <div className="border border-rule bg-paper-raised p-5">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="flex min-w-0 flex-col gap-3 sm:flex-row sm:items-center">
            <div className="flex flex-wrap items-center gap-3">
              {listLogoVariantSlots(league.data).map((slot) => (
                <LogoBadge
                  key={slot.key}
                  entity={league.data}
                  size={slot.size}
                  shape={slot.shape}
                  logoPath={slot.path}
                />
              ))}
            </div>
            <span className="break-words text-xl font-semibold text-ink" title={league.data.name}>
              {league.data.name}
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            <PillBadge label="Abbr" value={league.data.abbreviation} tone="accent" />
            <PillBadge label="Type" value={league.data.type} />
            <PillBadge label="Level" value={String(league.data.level ?? '-')} />
            <PillBadge label="DH" value={league.data.uses_dh ? 'Enabled' : 'Off'} />
            <PillBadge label="Innings" value={String(league.data.regulation_innings || 9)} />
            {league.data.extra_inning_ghost_runner ? (
              <PillBadge label="Ghost" value={`From ${league.data.ghost_runner_from_inning || 10}`} tone="accent" />
            ) : null}
            {league.data.mercy_rule_enabled ? (
              <PillBadge
                label="Mercy"
                value={`${league.data.mercy_rule_run_diff || 10} after ${league.data.mercy_rule_after_inning || 7}`}
                tone="warning"
              />
            ) : null}
          </div>
        </div>
        <p className="mt-3 text-sm text-ink-muted">
          {`${league.data.region || 'Global'} ${statusLabel(league.data.type)} environment with ${league.data.team_count} clubs and ${league.data.schedule_config?.total_games || '-'} scheduled games.`}
        </p>
      </div>

      <PageHeader
        showBack
        backFallback="/leagues"
        eyebrow={isHistorical ? 'Historical League Detail' : 'League Detail'}
        title={league.data.name}
        subtitle={
          isHistorical
            ? `Read-only archive for ${viewSeason}. Live sim clock remains ${currentSeason} — season picker only changes this page URL.`
            : 'Standings, leaders, and schedule for this competition.'
        }
        meta={[
          { label: 'Viewing', value: String(viewSeason ?? '—'), tone: isHistorical ? 'warning' : 'accent' },
          ...(isHistorical
            ? [{ label: 'Live clock', value: String(currentSeason), tone: 'default' }]
            : []),
          { label: 'Abbr', value: league.data.abbreviation, tone: 'accent' },
          { label: 'Type', value: league.data.type },
          { label: 'Level', value: String(league.data.level ?? '-') },
          { label: 'DH', value: league.data.uses_dh ? 'Enabled' : 'Off', tone: league.data.uses_dh ? 'success' : 'default' },
          { label: 'Innings', value: String(league.data.regulation_innings || 9) },
          ...(league.data.extra_inning_ghost_runner
            ? [{ label: 'Ghost runner', value: `From ${league.data.ghost_runner_from_inning || 10}`, tone: 'accent' }]
            : []),
          ...(league.data.mercy_rule_enabled
            ? [{
                label: 'Mercy',
                value: `${league.data.mercy_rule_run_diff || 10} after ${league.data.mercy_rule_after_inning || 7}`,
                tone: 'warning',
              }]
            : []),
        ]}
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <SeasonFilter season={viewSeason} years={availableYears} onChange={setViewSeason} />
            {isHistorical && viewSeason ? (
              <Link
                to={`/almanac/league/${leagueId}/${viewSeason}`}
                className="border border-warning/40 bg-warning-soft px-3 py-2 text-sm text-warning hover:border-warning"
              >
                Season almanac
              </Link>
            ) : null}
            <Link
              to={`/records/league/${leagueId}`}
              className="border border-link/40 bg-link/10 px-3 py-2 text-sm text-link hover:border-link"
            >
              Record books
            </Link>
            {!isHistorical ? <EditButton to={`/leagues/${leagueId}/edit`} /> : null}
          </div>
        }
      />

      <StatGrid
        items={[
          { label: 'Teams', value: league.data.team_count || 0, help: 'Clubs registered in this league' },
          {
            label: 'Schedule',
            value: league.data.schedule_config?.total_games || '-',
            help: statusLabel(league.data.schedule_config?.config_type),
          },
          {
            label: 'Movement Rules',
            value: rules.data?.length || 0,
            help: 'Promotion and relegation mappings',
          },
        ]}
      />

      <div className="min-w-0 space-y-6">
        <Panel
          id="league-standings"
          key={standingsFocus ? `league-standings-${standingsFocus}` : 'league-standings'}
          defaultExpanded={standingsFocus ? true : undefined}
          title={isHistorical ? `${viewSeason} Standings` : 'Standings'}
          subtitle={
            isHistorical
              ? 'Archived season table from league history.'
              : 'Current win table with division, subleague, or league grouping.'
          }
          collapsedLabel="Standings ▾"
          className="w-full scroll-mt-24"
          action={
            <StandingsGroupToggle
              value={groupMode}
              modes={isHistorical ? ['league'] : standingsGroupModes}
              onChange={(mode) => {
                const next = new URLSearchParams(searchParams)
                next.set('group', mode)
                setSearchParams(next)
              }}
            />
          }
        >
          <StandingsGroupView
            rows={standings.data || []}
            groupMode={groupMode}
            scopedToLeague
            groupOptions={standingsFeatures}
            wrapInPanels={false}
            emptyText="No standings data available."
            sortable={groupMode !== 'qualifiers'}
            defaultSort={
              hasDivisionRecords && (groupMode === 'division' || groupMode === 'qualifiers')
                ? null
                : { key: isHistorical ? 'final_standing' : 'win_pct', direction: isHistorical ? 'asc' : 'desc' }
            }
            columns={standingsColumns}
          />
          {structureCaption ? (
            <p className="mt-4 text-xs leading-relaxed text-ink-faint">{structureCaption}</p>
          ) : null}
        </Panel>

        {!isHistorical ? (
          <Panel
            title="Wins by game"
            subtitle="Cumulative wins for clubs in the current standings view."
            className="w-full"
          >
            <WinsByGameChart
              games={fullSchedule.data || []}
              standingsRows={standings.data || []}
              groupMode={groupMode}
              groupOptions={{ ...standingsFeatures, scopedToLeague: true }}
              season={viewSeason}
            />
          </Panel>
        ) : null}

        <Panel
          title="Season Timeline"
          subtitle="All clubs over seasons — logos on every point, hover to isolate, All clubs / Leaders only for density. League GB · playoff placement."
          className="min-w-0 w-full overflow-x-auto"
        >
          {timeline.loading && !timeline.data ? (
            <LoadingState label="Loading season timeline..." />
          ) : timeline.error ? (
            <ErrorState error={timeline.error} onRetry={() => timeline.reload()} />
          ) : (
            <SeasonTimelineChart timeline={timeline.data} loading={timeline.loading} />
          )}
        </Panel>

        <Panel
          title="Promotion / Relegation"
          subtitle="Rules that move or qualify clubs between leagues."
          className="w-full"
          action={<EditButton to={`/leagues/${leagueId}/edit`} />}
        >
          {(rules.data || []).length ? (
            <div className="space-y-3">
              {rules.data.map((rule) => (
                <div
                  key={rule.id}
                  className="flex flex-wrap items-center justify-between gap-3 border border-rule bg-paper-raised px-4 py-3"
                >
                  <div>
                    <p className="font-semibold text-ink">{rule.label}</p>
                    <p className="text-xs text-ink-muted">
                      {rule.scope === 'division' ? `Division: ${rule.from_division_name || '—'}` : 'Whole league'}
                      {rule.to_league_name ? (
                        <>
                          {' → '}
                          <EntityLink type="league" id={rule.to_league_id} className="text-link hover:text-link-hover">
                            {rule.to_league_name}
                          </EntityLink>
                        </>
                      ) : null}
                      {rule.tournament_name ? (
                        <>
                          {' · Tournament: '}
                          <EntityLink type="tournament" id={rule.tournament_id} className="text-link hover:text-link-hover">
                            {rule.tournament_name}
                          </EntityLink>
                        </>
                      ) : null}
                      {rule.start_season != null ? <> · starts {rule.start_season}</> : null}
                    </p>
                  </div>
                  <PillBadge
                    value={rule.rule_type}
                    tone={
                      rule.category === 'relegation'
                        ? 'danger'
                        : rule.category === 'promotion'
                          ? 'success'
                          : rule.category === 'wildcard'
                            ? 'warning'
                            : 'accent'
                    }
                  />
                </div>
              ))}
            </div>
          ) : (
            <p className="text-sm text-ink-muted">
              No movement rules yet. Add them on Edit League (Promo / Rel section).
            </p>
          )}
        </Panel>
      </div>

      {!isHistorical ? (
      <>
      <div className="grid items-start gap-6 xl:grid-cols-2">
        <Panel title="Batting Leaders" subtitle="Top league bats by OPS+ and run production.">
          <DataTable
            rows={stats.data?.batting || []}
            emptyText="No batting leaders available."
            columns={[
              {
                key: 'player',
                header: 'Player',
                render: (row) => (
                  <EntityLink type="player" id={row.player_id}>
                    {row.player || '—'}
                  </EntityLink>
                ),
              },
              {
                key: 'team_id',
                header: 'Team',
                render: (row) => (
                  <TeamMark
                    team={
                      row.team ||
                      (row.team_id
                        ? {
                            id: row.team_id,
                            abbreviation: row.team_abbreviation || teamInfoById[row.team_id]?.abbreviation,
                            name: teamInfoById[row.team_id]?.name,
                          }
                        : null)
                    }
                    size="xs"
                    link
                  />
                ),
              },
              { key: 'avg', header: 'AVG', render: (row) => formatDecimal(row.avg, 3) },
              { key: 'hr', header: 'HR' },
              { key: 'rbi', header: 'RBI' },
              { key: 'ops_plus', header: 'OPS+' },
            ]}
          />
        </Panel>

        <Panel title="Pitching Leaders" subtitle="Top league arms by ERA+ and strikeouts.">
          <DataTable
            rows={stats.data?.pitching || []}
            emptyText="No pitching leaders available."
            columns={[
              {
                key: 'player',
                header: 'Pitcher',
                render: (row) => (
                  <EntityLink type="player" id={row.player_id}>
                    {row.player || '—'}
                  </EntityLink>
                ),
              },
              {
                key: 'team_id',
                header: 'Team',
                render: (row) => (
                  <TeamMark
                    team={
                      row.team ||
                      (row.team_id
                        ? {
                            id: row.team_id,
                            abbreviation: row.team_abbreviation || teamInfoById[row.team_id]?.abbreviation,
                            name: teamInfoById[row.team_id]?.name,
                          }
                        : null)
                    }
                    size="xs"
                    link
                  />
                ),
              },
              { key: 'era', header: 'ERA', render: (row) => formatDecimal(row.era, 2) },
              { key: 'whip', header: 'WHIP', render: (row) => formatDecimal(row.whip, 2) },
              { key: 'so', header: 'SO' },
              { key: 'era_plus', header: 'ERA+' },
            ]}
          />
        </Panel>
      </div>

      <div className="grid items-start gap-6 xl:grid-cols-2">
        <Panel title="Recent Finals" subtitle="Latest completed league games.">
          <DataTable
            rows={completedGames}
            emptyText="No completed games recorded."
            columns={[
              {
                key: 'matchup',
                header: 'Matchup',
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

        <Panel title="Upcoming" subtitle="Next scheduled games inside this league.">
          <DataTable
            rows={upcomingGames}
            emptyText="No upcoming games on the schedule."
            columns={[
              {
                key: 'matchup',
                header: 'Matchup',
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
      </>
      ) : null}
    </div>
  )
}

export default LeagueDetail
