/*
 * FILE GUIDE — ContextSwitcher.jsx
 * What this is: Header dropdowns to switch league, team, or calendar event.
 * What the user sees: Always-on event switcher (or team switcher on team pages).
 * API endpoints: GET /api/leagues, /api/teams, /api/tournaments, /api/season/state,
 *   /api/calendar/:season
 */
import { useEffect, useMemo } from 'react'
import { useLocation, useMatch, useNavigate } from 'react-router-dom'

import LogoBadge from './LogoBadge.jsx'
import { useJson } from '../lib/api.js'
import { getBrandContextBarStyle, getBrandContextSelectStyle, groupBy, teamName } from '../lib/format.js'
import {
  activeContextSwitcherValue,
  buildContextSwitcherEvents,
  contextSwitcherSelectValue,
  familyContextEntity,
  hasResolvableLogo,
} from '../lib/contextSwitcherEvents.js'
import { buildEventLogoResolvePath, mergeEventLogoPayload } from '../lib/eventLogo.js'
import { LAST_LEAGUE_HREF_KEY, readStorageKey, writeStorageKey } from '../lib/storageKeys.js'

/** Shared height / type for all header context selects (SIM-447). */
const selectClassName =
  'h-9 min-w-[12rem] max-w-[18rem] rounded-lg border border-rule bg-paper-raised px-2.5 text-sm font-semibold leading-none text-ink outline-none transition focus:ring-2 focus:ring-link/40 focus:ring-offset-1 focus:ring-offset-paper disabled:cursor-wait disabled:opacity-60'

const barClassName =
  'flex h-9 min-w-0 items-center gap-2 rounded-lg border border-rule bg-paper-deep px-2'

function tournamentIdFromPath(pathname) {
  const match = pathname.match(/^\/tournaments\/(\d+)/)
  return match?.[1] ?? null
}

function readLastLeagueHref() {
  return readStorageKey(LAST_LEAGUE_HREF_KEY) || ''
}

function writeLastLeagueHref(href) {
  if (href) writeStorageKey(LAST_LEAGUE_HREF_KEY, href)
}

function BrandedContextBar({ entity, ariaLabel, value, disabled, onChange, children }) {
  const barStyle = getBrandContextBarStyle(entity)
  const selectStyle = getBrandContextSelectStyle(entity)

  return (
    <div className={barClassName} style={barStyle}>
      {entity ? <LogoBadge entity={entity} size="header" shape="rounded-lg" /> : null}
      <select
        value={value}
        onChange={onChange}
        className={selectClassName}
        style={{
          ...selectStyle,
          ['--tw-ring-color']: selectStyle.borderColor,
        }}
        disabled={disabled}
        aria-label={ariaLabel}
      >
        {children}
      </select>
    </div>
  )
}

function EventContextSwitcher({
  currentValue,
  currentEntity,
  currentTournament,
  currentLabel,
  season,
  tournaments,
  calendarRows,
  leagues,
  loading,
}) {
  const navigate = useNavigate()
  const options = useMemo(
    () =>
      buildContextSwitcherEvents({
        season,
        calendarRows,
        tournaments,
        leagues,
        currentTournament,
        currentHref: currentValue,
        currentLabel,
      }),
    [season, calendarRows, tournaments, leagues, currentTournament, currentValue, currentLabel],
  )
  const selectValue = contextSwitcherSelectValue({ currentValue, options })

  return (
    <BrandedContextBar
      entity={currentEntity}
      value={selectValue}
      onChange={(event) => {
        const next = event.target.value
        if (!next) return
        if (next.startsWith('/leagues/')) {
          writeLastLeagueHref(next)
        }
        navigate(next)
      }}
      disabled={loading && !options.length}
      ariaLabel="Switch calendar event"
    >
      {options.length ? (
        options.map((row) => (
          <option key={row.value} value={row.value}>
            {row.label}
          </option>
        ))
      ) : (
        <option value={selectValue}>{currentEntity?.name || 'Events'}</option>
      )}
    </BrandedContextBar>
  )
}

function ContextSwitcher() {
  const navigate = useNavigate()
  const location = useLocation()
  const leagueMatch = useMatch('/leagues/:leagueId')
  const familyMatch = useMatch('/tournaments/family/:familyKey')
  const teamMatch = useMatch('/teams/:teamId')
  const leagueId = leagueMatch?.params?.leagueId
  const teamParam = teamMatch?.params?.teamId
  const teamId = teamParam && /^\d+$/.test(teamParam) ? teamParam : undefined
  const tournamentId = tournamentIdFromPath(location.pathname)
  const onFamily = Boolean(familyMatch)

  const teams = useJson('/api/teams/picker?include_national=1', { enabled: Boolean(teamId) })
  const teamDetail = useJson(teamId ? `/api/teams/${teamId}` : null, { enabled: Boolean(teamId) })
  const leagues = useJson('/api/leagues')
  const tournaments = useJson('/api/tournaments')
  const seasonState = useJson('/api/season/state')
  const season = seasonState.data?.season
  const calendar = useJson(season != null ? `/api/calendar/${season}` : null, {
    enabled: season != null,
    deps: [season],
  })
  const tournamentDetail = useJson(
    tournamentId ? `/api/tournaments/${tournamentId}` : null,
    { enabled: Boolean(tournamentId), deps: [tournamentId] },
  )

  const tournamentRows = tournaments.data || []
  const calendarRows = calendar.data || []
  const leagueRows = leagues.data || []
  const routeTournamentRow = tournamentId
    ? tournamentRows.find((tournament) => String(tournament.id) === String(tournamentId))
    : null
  const routeTournamentRecord = routeTournamentRow || tournamentDetail.data || null
  const routeTournamentLoading = Boolean(
    tournamentId &&
      !routeTournamentRecord &&
      (tournaments.loading || tournamentDetail.loading),
  )
  const routeTournamentBaseEntity = tournamentId
    ? routeTournamentRecord ||
      (routeTournamentLoading
        ? { id: tournamentId, abbreviation: '…', name: 'Loading event…', _loading: true }
        : { id: tournamentId, name: `Event ${tournamentId}`, abbreviation: 'EV' })
    : null
  const shouldResolveEventLogo = Boolean(
    routeTournamentRecord &&
      String(routeTournamentRecord.name || '').trim() &&
      !hasResolvableLogo(routeTournamentBaseEntity),
  )
  const eventLogoResolvePath = shouldResolveEventLogo
    ? buildEventLogoResolvePath({
        name: routeTournamentBaseEntity.name,
        abbreviation: routeTournamentBaseEntity.abbreviation,
      })
    : null
  const eventLogo = useJson(eventLogoResolvePath, {
    enabled: Boolean(eventLogoResolvePath),
    deps: [eventLogoResolvePath],
  })
  const routeTournamentEntity = routeTournamentBaseEntity
    ? mergeEventLogoPayload(routeTournamentBaseEntity, eventLogo.data)
    : null

  useEffect(() => {
    if (leagueId) {
      writeLastLeagueHref(`/leagues/${leagueId}`)
    }
  }, [leagueId])

  const currentIsNational = Boolean(teamDetail.data?.is_national)

  const groupedTeams = useMemo(() => {
    const seen = new Set()
    const filtered = (teams.data || []).filter((team) => {
      const isNational = Boolean(team.is_national)
      if (isNational !== currentIsNational) return false
      if (seen.has(team.id)) return false
      seen.add(team.id)
      return true
    })
    const sorted = [...filtered].sort((a, b) => teamName(a).localeCompare(teamName(b)))
    if (currentIsNational) return [['National Teams', sorted]]
    return Object.entries(groupBy(sorted, (team) => team.league_name || 'Independent')).sort(([a], [b]) =>
      a.localeCompare(b),
    )
  }, [teams.data, currentIsNational])

  const teamSelectOptions = useMemo(() => {
    const byId = new Map()
    for (const [, leagueTeams] of groupedTeams) {
      for (const team of leagueTeams) byId.set(String(team.id), team)
    }
    return [...byId.values()]
  }, [groupedTeams])

  if (teamId) {
    const currentTeam =
      (teams.data || []).find((team) => String(team.id) === String(teamId)) ||
      teamDetail.data ||
      (teams.loading || teamDetail.loading
        ? { id: teamId, abbreviation: '…', name: 'Loading team…', _loading: true }
        : null)
    const teamOptionLabel = currentTeam ? teamName(currentTeam) : `Team ${teamId}`

    return (
      <BrandedContextBar
        entity={currentTeam}
        value={teamId}
        onChange={(event) => navigate(`/teams/${event.target.value}`)}
        disabled={(teams.loading || teamDetail.loading) && !teamSelectOptions.length && !currentTeam}
        ariaLabel="Switch team"
      >
        {teamSelectOptions.length ? (
          currentIsNational ? (
            teamSelectOptions.map((team) => (
              <option key={team.id} value={team.id}>
                {team.abbreviation ? `${team.abbreviation} · ${teamName(team)}` : teamName(team)}
              </option>
            ))
          ) : (
            groupedTeams.map(([leagueName, leagueTeams]) => (
              <optgroup key={leagueName} label={leagueName}>
                {leagueTeams.map((team) => (
                  <option key={team.id} value={team.id}>
                    {team.abbreviation ? `${team.abbreviation} · ${teamName(team)}` : teamName(team)}
                  </option>
                ))}
              </optgroup>
            ))
          )
        ) : (
          <option value={teamId}>{teamOptionLabel}</option>
        )}
      </BrandedContextBar>
    )
  }

  const options = buildContextSwitcherEvents({
    season,
    calendarRows,
    tournaments: tournamentRows,
    leagues: leagueRows,
    currentTournament: routeTournamentEntity,
    currentHref: tournamentId ? `/tournaments/${tournamentId}` : '',
    currentLabel: routeTournamentEntity?.name || '',
  })

  let currentValue = ''
  let currentEntity
  if (tournamentId) {
    currentValue = `/tournaments/${tournamentId}`
    currentEntity = routeTournamentEntity || { id: tournamentId, name: `Event ${tournamentId}` }
  } else if (leagueId) {
    const row = leagueRows.find((league) => String(league.id) === String(leagueId))
    currentValue = `/leagues/${leagueId}`
    currentEntity = row || { id: leagueId, name: 'League', _loading: leagues.loading }
  } else if (onFamily) {
    const familyKey = familyMatch?.params?.familyKey || 'bigxii'
    currentValue =
      calendarRows.find((row) => row.kind === 'family')?.href ||
      `/tournaments/family/${familyKey}`
    currentEntity = familyContextEntity({ calendarRows, tournaments: tournamentRows })
  } else {
    const lastLeague = readLastLeagueHref()
    const known = new Set(options.map((row) => row.value))
    if (lastLeague && known.has(lastLeague)) {
      currentValue = lastLeague
      const league = leagueRows.find((row) => `/leagues/${row.id}` === lastLeague)
      currentEntity = league || { name: 'League', abbreviation: 'LG' }
    } else {
      currentValue = activeContextSwitcherValue({ calendarRows, options })
      const match = options.find((row) => row.value === currentValue)
      if (match?.kind === 'family' || calendarRows.find((row) => row.current)?.kind === 'family') {
        currentEntity =
          match?.entity || familyContextEntity({ calendarRows, tournaments: tournamentRows })
      } else if (match?.kind === 'league' && match.leagueId != null) {
        currentEntity =
          leagueRows.find((row) => String(row.id) === String(match.leagueId)) || {
            name: match.label || 'League',
            abbreviation: 'LG',
          }
      } else if (match?.tournamentId != null) {
        currentEntity =
          tournamentRows.find((row) => String(row.id) === String(match.tournamentId)) || {
            name: match.label || 'Active event',
            abbreviation: 'EV',
          }
      } else {
        currentEntity = { name: match?.label || 'Active event', abbreviation: 'EV' }
      }
    }
  }

  return (
    <EventContextSwitcher
      currentValue={currentValue}
      currentEntity={currentEntity}
      currentTournament={routeTournamentEntity}
      currentLabel={routeTournamentEntity?.name || ''}
      season={season}
      tournaments={tournamentRows}
      calendarRows={calendarRows}
      leagues={leagueRows}
      loading={
        (tournaments.loading && !tournamentRows.length) ||
        (calendar.loading && !calendarRows.length) ||
        (leagues.loading && !leagueRows.length) ||
        seasonState.loading
      }
    />
  )
}

export default ContextSwitcher
