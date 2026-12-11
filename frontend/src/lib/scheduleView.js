/*
 * FILE GUIDE — scheduleView.js
 * What this is: Pure helpers for the cross-competition schedule slate (SIM-507).
 * What the user sees: Games listed by sim Day N / season year; series grouped only when series_id is set.
 * API endpoints: none (shapes GET /api/schedule responses).
 */

import { formatSimWhen } from './format.js'

/** Empty filter bag for the schedule page query string. */
export function emptyScheduleFilters() {
  return {
    leagueId: '',
    teamId: '',
    tournamentId: '',
    date: '',
  }
}

/**
 * UI label for a stored slate ISO date — Day N, season year only (never YYYY-MM-DD).
 * The API still filters on Game.date ISO; this is display-only.
 */
export function scheduleDayLabel(isoOrRow, season) {
  if (isoOrRow == null || isoOrRow === '') {
    return ''
  }
  if (typeof isoOrRow === 'string' || typeof isoOrRow === 'number' || isoOrRow instanceof Date) {
    return formatSimWhen(isoOrRow, season)
  }
  return formatSimWhen({ ...isoOrRow, season: isoOrRow.season ?? season }, season)
}

/**
 * Build /api/schedule URL for a season and optional filters.
 */
export function buildScheduleUrl(season, filters = emptyScheduleFilters()) {
  if (!season) {
    return null
  }
  const params = new URLSearchParams()
  params.set('season', String(season))
  if (filters.date) {
    params.set('date', String(filters.date))
  }
  if (filters.leagueId) {
    params.set('league_id', String(filters.leagueId))
  }
  if (filters.teamId) {
    params.set('team_id', String(filters.teamId))
  }
  if (filters.tournamentId) {
    params.set('tournament_id', String(filters.tournamentId))
  }
  return `/api/schedule?${params.toString()}`
}

/**
 * Score/status label for a schedule row — finals keep scores; others keep status.
 */
export function scheduleGameResult(game) {
  if (!game) {
    return '—'
  }
  if (game.status === 'final') {
    const away = game.away_score ?? 0
    const home = game.home_score ?? 0
    return `${away} - ${home}`
  }
  return game.status || 'scheduled'
}

/**
 * Group flat schedule games into series buckets.
 * Only games with a non-empty series_id share a group; others stay chronological singles.
 */
export function groupScheduleGames(games) {
  const rows = Array.isArray(games) ? games : []
  const groups = []
  const seriesIndex = new Map()

  for (const game of rows) {
    const seriesId = game?.series_id || null
    if (!seriesId) {
      groups.push({
        seriesId: null,
        label: null,
        games: [game],
      })
      continue
    }
    if (seriesIndex.has(seriesId)) {
      const existing = groups[seriesIndex.get(seriesId)]
      existing.games.push(game)
      continue
    }
    seriesIndex.set(seriesId, groups.length)
    const numbers = rows
      .filter((row) => row?.series_id === seriesId)
      .map((row) => row.series_game_number)
      .filter((value) => value != null)
    const label =
      numbers.length > 1
        ? `Series · Games ${Math.min(...numbers)}–${Math.max(...numbers)}`
        : numbers.length === 1
          ? `Series · Game ${numbers[0]}`
          : 'Series'
    groups.push({
      seriesId,
      label,
      games: [game],
    })
  }

  for (const group of groups) {
    if (!group.seriesId) {
      continue
    }
    group.games.sort((left, right) => {
      const leftNumber = left.series_game_number ?? 0
      const rightNumber = right.series_game_number ?? 0
      if (leftNumber !== rightNumber) {
        return leftNumber - rightNumber
      }
      return (left.id ?? 0) - (right.id ?? 0)
    })
  }

  return groups
}

/**
 * Bucket games by ISO date, then apply series grouping inside each day.
 * Used for Auto/upcoming multi-day slates.
 */
export function groupScheduleDays(games) {
  const rows = Array.isArray(games) ? games : []
  const byDate = new Map()
  for (const game of rows) {
    const key = game?.date || ''
    if (!byDate.has(key)) {
      byDate.set(key, [])
    }
    byDate.get(key).push(game)
  }
  return [...byDate.entries()].map(([date, dayGames]) => ({
    date,
    groups: groupScheduleGames(dayGames),
  }))
}

/** True when a schedule game should open box score / game log. */
export function scheduleGameLinksToDetail(game) {
  if (!game?.id) {
    return false
  }
  return game.status === 'final' || Boolean(game.away_score != null || game.home_score != null)
}

/**
 * Empty-state copy for the schedule slate.
 */
export function scheduleEmptyText({ games, availableDates, filters, viewMode } = {}) {
  const hasFilters = Boolean(filters?.leagueId || filters?.teamId || filters?.tournamentId || filters?.date)
  if (Array.isArray(games) && games.length > 0) {
    return null
  }
  if (hasFilters) {
    return filters?.date
      ? 'No games match these filters for the selected day.'
      : 'No games match these filters.'
  }
  if (Array.isArray(availableDates) && availableDates.length === 0) {
    return 'No games are scheduled in this season yet.'
  }
  if (viewMode === 'upcoming') {
    return 'No upcoming scheduled games from the current sim day.'
  }
  return 'No games on this day.'
}
