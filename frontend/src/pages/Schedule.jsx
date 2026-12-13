/*
 * FILE GUIDE — Schedule.jsx
 * What this is: Cross-competition game slate by sim day (SIM-507).
 * What the user sees: Day N picker (never Gregorian ISO), league/team/tournament filters,
 *   Auto upcoming window (future scheduled), ~4-column cards; finals open box score.
 * API endpoints: GET /api/schedule, /api/leagues, /api/teams, /api/tournaments
 */
import { Fragment, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import MatchupMark from '../components/MatchupMark.jsx'
import { HelpTip } from '../components/AuthoringKit.jsx'
import PillBadge from '../components/PillBadge.jsx'
import SeasonFilter from '../components/SeasonFilter.jsx'
import { useJson } from '../lib/api.js'
import { formatSimWhen, statusLabel } from '../lib/format.js'
import { RESULTS_TIPS } from '../lib/gameplayFieldTips.js'
import { useSeasonSelection } from '../lib/season.js'
import {
  buildScheduleUrl,
  emptyScheduleFilters,
  groupScheduleDays,
  groupScheduleGames,
  scheduleDayLabel,
  scheduleEmptyText,
  scheduleGameLinksToDetail,
  scheduleGameResult,
} from '../lib/scheduleView.js'

const filterControlClassName =
  'border border-rule bg-paper-raised px-2 py-1.5 text-sm text-ink outline-none focus:border-ink'

/**
 * One game card — finals navigate to box score / game log.
 */
function ScheduleGameCard({ game }) {
  const result = scheduleGameResult(game)
  const opensDetail = scheduleGameLinksToDetail(game)
  const body = (
    <>
      <MatchupMark
        awayTeam={game.away_team}
        homeTeam={game.home_team}
        gameId={opensDetail ? null : game.id}
        score={game.status === 'final' ? result : null}
      />
      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-ink-muted">
        <span>{formatSimWhen(game)}</span>
        {game.competition_name ? (
          !opensDetail && game.competition_kind === 'tournament' && game.competition_id ? (
            <Link to={`/tournaments/${game.competition_id}`} className="hover:text-ink">
              {game.competition_name}
            </Link>
          ) : !opensDetail && game.competition_kind === 'league' && game.competition_id ? (
            <Link to={`/leagues/${game.competition_id}`} className="hover:text-ink">
              {game.competition_name}
            </Link>
          ) : (
            <span>{game.competition_name}</span>
          )
        ) : null}
        {game.series_game_number != null ? (
          <span className="inline-flex items-center gap-1">
            G{game.series_game_number}
            <HelpTip content={RESULTS_TIPS.seriesGame} label="About series game number" />
          </span>
        ) : null}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {game.status !== 'final' ? (
          <span className="text-sm font-semibold tabular-nums text-ink">{result}</span>
        ) : null}
        <PillBadge value={statusLabel(game.status)} />
        <PillBadge value={statusLabel(game.game_type)} tone="accent" />
      </div>
    </>
  )

  const cardClassName =
    'block h-full border border-rule bg-paper px-3 py-2.5 transition hover:border-ink/40'

  if (opensDetail) {
    return (
      <Link to={`/games/${game.id}`} className={`${cardClassName} hover:bg-paper-raised/80`}>
        {body}
      </Link>
    )
  }

  return <div className={cardClassName}>{body}</div>
}

/**
 * Series-aware ~4-column game grid. Solo games share one grid; series keep a full-width header.
 */
function ScheduleGameGrid({ groups }) {
  return (
    <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
      {groups.map((group, index) => (
        <Fragment key={group.seriesId || `solo-${group.games[0]?.id || index}`}>
          {group.label ? (
            <div className="col-span-full border border-rule bg-paper-raised/40 px-3 py-2 text-xs font-semibold uppercase tracking-[0.14em] text-ink-muted">
              {group.label}
              {group.games[0]?.bracket_slot ? (
                <span className="ml-2 font-normal normal-case tracking-normal text-ink-faint">
                  {group.games[0].bracket_slot}
                </span>
              ) : null}
            </div>
          ) : null}
          {group.games.map((game) => (
            <ScheduleGameCard key={game.id} game={game} />
          ))}
        </Fragment>
      ))}
    </div>
  )
}

/**
 * Commissioner schedule view across leagues and tournaments for one season day.
 */
function Schedule() {
  const { season, setSeason, availableYears, seasonState } = useSeasonSelection()
  const [filters, setFilters] = useState(emptyScheduleFilters)
  const leagues = useJson('/api/leagues')
  const teams = useJson('/api/teams')
  const tournaments = useJson('/api/tournaments')

  const scheduleUrl = useMemo(() => buildScheduleUrl(season, filters), [season, filters])
  const schedule = useJson(scheduleUrl, { enabled: Boolean(scheduleUrl), deps: [scheduleUrl] })

  useEffect(() => {
    setFilters(emptyScheduleFilters())
  }, [season])

  const games = schedule.data?.games || []
  const availableDates = schedule.data?.available_dates || []
  const viewMode = filters.date ? 'day' : schedule.data?.view_mode || 'day'
  const viewDate = filters.date || schedule.data?.date || ''
  const daySections = useMemo(() => {
    if (viewMode === 'upcoming') {
      return groupScheduleDays(games)
    }
    return [{ date: viewDate, groups: groupScheduleGames(games) }]
  }, [games, viewDate, viewMode])
  const emptyText = scheduleEmptyText({ games, availableDates, filters, viewMode })

  const seasonTournaments = useMemo(() => {
    const rows = tournaments.data || []
    return rows.filter((row) => Number(row.season) === Number(season))
  }, [tournaments.data, season])

  const teamOptions = useMemo(() => {
    const rows = teams.data || []
    return [...rows].sort((left, right) =>
      String(left.name || '').localeCompare(String(right.name || ''), undefined, {
        sensitivity: 'base',
      }),
    )
  }, [teams.data])

  function updateFilter(key, value) {
    setFilters((current) => ({ ...current, [key]: value }))
  }

  if (
    (seasonState.loading || leagues.loading || teams.loading || tournaments.loading || schedule.loading) &&
    !schedule.data
  ) {
    return <LoadingState label="Loading schedule slate..." />
  }

  if (seasonState.error || leagues.error || teams.error || tournaments.error || schedule.error) {
    return (
      <ErrorState
        error={
          seasonState.error || leagues.error || teams.error || tournaments.error || schedule.error
        }
        onRetry={() =>
          [seasonState, leagues, teams, tournaments, schedule].forEach((query) => query.reload())
        }
      />
    )
  }

  const panelTitle =
    viewMode === 'upcoming'
      ? 'Upcoming · from sim day'
      : viewDate
        ? `Games · ${scheduleDayLabel(viewDate, season)}`
        : 'Games'

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Commissioner"
        title="Schedule"
        subtitle="Browse by sim day or leave Auto for upcoming scheduled games. Finals open the box score."
        meta={[
          { label: 'Season', value: String(season || '—') },
          {
            label: 'Day',
            value:
              viewMode === 'upcoming'
                ? `From ${scheduleDayLabel(viewDate, season) || 'sim day'}`
                : scheduleDayLabel(viewDate, season) || '—',
          },
          { label: 'Games', value: String(games.length) },
        ]}
      />

      <Panel title="Filters" subtitle="Season isolation is strict — historical years never pull current games.">
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.14em] text-ink-muted">
            Season
            <SeasonFilter season={season} years={availableYears} onChange={setSeason} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.14em] text-ink-muted">
            Day
            <select
              className={filterControlClassName}
              value={filters.date}
              onChange={(event) => updateFilter('date', event.target.value)}
              aria-label="Filter by sim day"
            >
              <option value="">
                Auto
                {viewDate && !filters.date
                  ? viewMode === 'upcoming'
                    ? ` → from ${scheduleDayLabel(viewDate, season)}`
                    : ` → ${scheduleDayLabel(viewDate, season)}`
                  : ' (upcoming / first day)'}
              </option>
              {availableDates.map((iso) => (
                <option key={iso} value={iso}>
                  {scheduleDayLabel(iso, season)}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.14em] text-ink-muted">
            League
            <select
              className={filterControlClassName}
              value={filters.leagueId}
              onChange={(event) => updateFilter('leagueId', event.target.value)}
            >
              <option value="">All leagues</option>
              {(leagues.data || []).map((league) => (
                <option key={league.id} value={String(league.id)}>
                  {league.name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.14em] text-ink-muted">
            Team
            <select
              className={filterControlClassName}
              value={filters.teamId}
              onChange={(event) => updateFilter('teamId', event.target.value)}
            >
              <option value="">All teams</option>
              {teamOptions.map((team) => (
                <option key={team.id} value={String(team.id)}>
                  {team.name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.14em] text-ink-muted">
            Tournament
            <select
              className={filterControlClassName}
              value={filters.tournamentId}
              onChange={(event) => updateFilter('tournamentId', event.target.value)}
            >
              <option value="">All tournaments</option>
              {seasonTournaments.map((tournament) => (
                <option key={tournament.id} value={String(tournament.id)}>
                  {tournament.name}
                </option>
              ))}
            </select>
          </label>
        </div>
      </Panel>

      <Panel
        title={panelTitle}
        subtitle="Finals open box score / game log. Scheduled cards stay on the slate until played."
      >
        {emptyText ? (
          <p className="text-sm text-ink-muted">{emptyText}</p>
        ) : (
          <div className="space-y-6">
            {daySections.map((section) => (
              <div key={section.date || 'slate'} className="space-y-3">
                {viewMode === 'upcoming' && section.date ? (
                  <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-ink-muted">
                    {scheduleDayLabel(section.date, season)}
                  </h3>
                ) : null}
                <ScheduleGameGrid groups={section.groups} />
              </div>
            ))}
          </div>
        )}
      </Panel>
    </div>
  )
}

export default Schedule
