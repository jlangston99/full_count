/*
 * FILE GUIDE — berthAssignment.js
 * What this is: Which teams belong in a berth assign dropdown.
 * What the user sees: Club GAC rows list clubs (and a source league’s clubs); NT events list nations.
 * API endpoints: Filters rows from GET /api/teams/picker.
 */

/**
 * True when this berth feeds a national-team tournament.
 */
export function berthWantsNationalTeams(row, fallbackTargetSource) {
  const source = String(row?.target_team_source || fallbackTargetSource || '').toLowerCase()
  if (source === 'national') {
    return true
  }
  if (source === 'club') {
    return false
  }
  const type = String(row?.target_tournament_type || '').toLowerCase()
  return type === 'international'
}

/**
 * Clubs for a club tournament (GAC, playoffs); national teams for international events.
 * League-table berths also narrow to that source league's clubs.
 */
export function teamsForBerthAssignment(row, teams = [], fallbackTargetSource = null) {
  const list = Array.isArray(teams) ? teams : []
  const wantsNational = berthWantsNationalTeams(row, fallbackTargetSource)
  let filtered = list.filter((team) => Boolean(team.is_national) === wantsNational)
  const leagueId = row?.source_league_id ?? row?.source_league?.id
  if (!wantsNational && leagueId != null && leagueId !== '') {
    const leagueClubs = filtered.filter((team) => Number(team.league_id) === Number(leagueId))
    if (leagueClubs.length) {
      filtered = leagueClubs
    }
  }
  const assignedId = row?.assigned_team_id
  if (assignedId != null && !filtered.some((team) => Number(team.id) === Number(assignedId))) {
    const extra = list.find((team) => Number(team.id) === Number(assignedId))
    if (extra) {
      filtered = [extra, ...filtered]
    }
  }
  return filtered
}
