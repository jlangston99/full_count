/*
 * FILE GUIDE — authoringNext.js
 * What this is: One-shot next-step links after a league, team, or tournament is created.
 * What the user sees: Nothing directly — the detail strip reads these actions.
 * API endpoints: None
 */

/**
 * True only for the create navigation that just landed on this object.
 * A refresh has no location state, so the strip stays hidden.
 */
export function showsAuthoringNext(locationState, kind) {
  return locationState?.authoringNext === kind
}

/**
 * League strip: add clubs, open the schedule editor, scroll standings, or start another league.
 */
export function leagueNextActions(leagueId) {
  const id = encodeURIComponent(String(leagueId))
  return [
    { id: 'teams', label: 'Edit teams', to: `/teams/new?league_id=${id}` },
    { id: 'schedule', label: 'Edit schedule', to: `/leagues/${id}/edit#league-schedule` },
    { id: 'standings', label: 'Open standings', scrollTo: 'league-standings' },
    { id: 'another', label: 'Create another', to: '/create-league' },
  ]
}

/**
 * Team strip: park and colors live on Edit Team.
 */
export function teamNextActions(teamId) {
  const id = encodeURIComponent(String(teamId))
  return [{ id: 'park', label: 'Edit park & colors', to: `/teams/${id}/edit` }]
}

/**
 * Tournament strip: stage editor, berth anchor, or another tournament.
 */
export function tournamentNextActions(tournamentId) {
  const id = encodeURIComponent(String(tournamentId))
  return [
    { id: 'stages', label: 'Edit stages', to: `/tournaments/${id}/edit` },
    { id: 'berths', label: 'Add berths', to: `/tournaments/${id}#berths` },
    { id: 'another', label: 'Create another', to: '/create-tournament' },
  ]
}
