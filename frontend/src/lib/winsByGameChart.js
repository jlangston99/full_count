/*
 * FILE GUIDE — winsByGameChart.js
 * What this is: Pure helpers for the Wins by game chart (season filter + series).
 * What the user sees: Current-season win lines on League Detail.
 * API endpoints: None; operates on schedule payloads from the parent page
 */

/**
 * True when the standings row is currently in a playoff / wildcard berth.
 */
export function isPlayoffTeam(row) {
  if (!row) {
    return false
  }
  if (row.wildcard_group === 'direct_playoff' || row.wildcard_group === 'wildcard') {
    return true
  }
  if (
    (row.qualifications || []).some(
      (qualification) =>
        qualification.category === 'playoff' ||
        qualification.category === 'wildcard' ||
        qualification.direct_playoff ||
        qualification.wildcard_slot ||
        qualification.rule_type === 'playoff' ||
        qualification.rule_type === 'wildcard',
    )
  ) {
    return true
  }
  return (row.advancement_markers || []).some((marker) => ['x', 'v', 'wc'].includes(marker))
}

/**
 * Keep only games tagged with the requested season (SIM-34 safety net).
 */
export function filterGamesForSeason(games = [], season = null) {
  if (season == null || season === '') {
    return games
  }
  const seasonNumber = Number(season)
  if (!Number.isFinite(seasonNumber)) {
    return games
  }
  return games.filter((game) => Number(game?.season) === seasonNumber)
}

/**
 * Cumulative W vs own GP from final regular-season games.
 */
export function buildTeamWinSeries(games = [], teamIds = []) {
  const idSet = new Set(teamIds)
  const series = Object.fromEntries(teamIds.map((id) => [id, []]))
  const wins = Object.fromEntries(teamIds.map((id) => [id, 0]))
  const gp = Object.fromEntries(teamIds.map((id) => [id, 0]))

  const finals = [...games]
    .filter((game) => game?.status === 'final' && !game.tournament_id)
    .sort((left, right) => {
      const dateCmp = String(left.date || '').localeCompare(String(right.date || ''))
      if (dateCmp !== 0) {
        return dateCmp
      }
      return (left.id || 0) - (right.id || 0)
    })

  for (const game of finals) {
    const homeId = game.home_team?.id
    const awayId = game.away_team?.id
    const homeScore = Number(game.home_score) || 0
    const awayScore = Number(game.away_score) || 0

    if (idSet.has(homeId)) {
      gp[homeId] += 1
      if (homeScore > awayScore) {
        wins[homeId] += 1
      }
      series[homeId].push({ gp: gp[homeId], wins: wins[homeId] })
    }
    if (idSet.has(awayId)) {
      gp[awayId] += 1
      if (awayScore > homeScore) {
        wins[awayId] += 1
      }
      series[awayId].push({ gp: gp[awayId], wins: wins[awayId] })
    }
  }

  return series
}
