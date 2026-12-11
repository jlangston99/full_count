/*
 * FILE GUIDE — contextSwitcherEvents.js
 * What this is: Calendar-ordered options for the header ContextSwitcher (SIM-447).
 * What the user sees: Events in schedule order; each league listed; playoffs split.
 * API endpoints: Shapes rows from GET /api/calendar/:season + /api/tournaments + /api/leagues.
 */

import { BIG_XII_FAMILY_HREF, BIG_XII_FAMILY_NAME } from './tournamentAuthoring.js'

/** Logo abbr for the shared Big XII Tables mark (matches backend FAMILY_LOGO_ABBR). */
export const BIG_XII_FAMILY_LOGO_ABBR = 'BXII'

function compareRuntimeOrder(left, right) {
  const leftOrder = left?.runtime_order
  const rightOrder = right?.runtime_order
  if (Array.isArray(leftOrder) && Array.isArray(rightOrder)) {
    for (let index = 0; index < Math.max(leftOrder.length, rightOrder.length); index += 1) {
      const leftValue = leftOrder[index] ?? 0
      const rightValue = rightOrder[index] ?? 0
      if (leftValue !== rightValue) {
        return leftValue < rightValue ? -1 : 1
      }
    }
    return 0
  }
  return (left?.id || 0) - (right?.id || 0)
}

function isPlayoffTournament(row) {
  const type = String(row?.type || '').toLowerCase()
  return type === 'postseason' || type === 'postseason_i'
}

function isGacTournament(row) {
  const type = String(row?.type || '').toLowerCase()
  return type === 'gac' || type === 'postseason_ii'
}

function tournamentHref(tournamentId) {
  return tournamentId == null || tournamentId === '' ? '' : `/tournaments/${tournamentId}`
}

function tournamentIdFromHref(href) {
  const match = String(href || '').match(/^\/tournaments\/(\d+)(?:[/?#]|$)/)
  return match?.[1] ?? null
}

/**
 * Keep the page's event selected when it is an off-season/next-season row.
 * Falling back to options[0] showed Asia Cup while viewing American Cup (SIM-489).
 */
export function contextSwitcherSelectValue({ currentValue, options = [] } = {}) {
  if (currentValue && (options || []).some((row) => row.value === currentValue)) {
    return currentValue
  }
  // Tournament detail pages own the selected href even when the clock-season
  // list omitted it. Other contexts (including family pages) keep the old fallback.
  if (currentValue && tournamentIdFromHref(currentValue)) {
    return currentValue
  }
  return options[0]?.value || currentValue || ''
}

function appendCurrentTournamentOption({
  options,
  seen,
  year,
  currentTournament,
  currentHref,
  currentLabel,
  anySeasonById,
}) {
  const currentTournamentId =
    currentTournament?.id != null ? currentTournament.id : tournamentIdFromHref(currentHref)
  const activeHref = tournamentHref(currentTournamentId) || currentHref
  if (!activeHref || seen.has(activeHref)) {
    return
  }
  const tournament =
    currentTournament ||
    anySeasonById.get(Number(currentTournamentId)) ||
    (currentTournamentId != null
      ? { id: currentTournamentId, name: currentLabel || 'Tournament' }
      : null)
  const label =
    tournament?.name ||
    currentLabel ||
    (currentTournamentId != null ? `Tournament ${currentTournamentId}` : 'Current event')
  const tournamentSeason = Number(tournament?.season)
  options.push({
    value: activeHref,
    label,
    kind: 'tournament',
    tournamentId: currentTournamentId,
    entity: tournament,
    offSeason: Number.isFinite(tournamentSeason) && tournamentSeason !== year,
  })
}

/**
 * Build header dropdown options from the season calendar.
 * Each league is its own entry. Playoff tournaments stay individual.
 *
 * A tournament page can point at an event outside the clock season (for
 * example next year's American Cup during the offseason). Pass the page's
 * tournament/href so it is appended instead of letting the select fall back to
 * the first option in the list (SIM-489).
 */
export function buildContextSwitcherEvents({
  season,
  calendarRows = [],
  tournaments = [],
  leagues = [],
  currentTournament = null,
  currentHref = '',
  currentLabel = '',
} = {}) {
  const year = Number(season)
  const allTournaments = tournaments || []
  const seasonTournaments = allTournaments.filter((row) => Number(row.season) === year)
  const byId = new Map(seasonTournaments.map((row) => [Number(row.id), row]))
  const anySeasonById = new Map(allTournaments.map((row) => [Number(row.id), row]))
  const leagueRows = [...(leagues || [])].sort((left, right) =>
    String(left.name || '').localeCompare(String(right.name || '')),
  )
  const options = []
  const seen = new Set()

  function pushOption(value, label, meta = {}) {
    if (!value || seen.has(value)) return
    seen.add(value)
    options.push({ value, label, ...meta })
  }

  const rows = [...(calendarRows || [])].sort(
    (left, right) => (left.schedule_index ?? 0) - (right.schedule_index ?? 0),
  )

  for (const row of rows) {
    const kind = String(row.kind || '').toLowerCase()
    if (kind === 'offseason') {
      continue
    }
    if (kind === 'league') {
      if (leagueRows.length) {
        for (const league of leagueRows) {
          pushOption(`/leagues/${league.id}`, league.name || `League ${league.id}`, {
            kind: 'league',
            leagueId: league.id,
          })
        }
      } else {
        pushOption('/leagues', 'League', { kind: 'league' })
      }
      continue
    }
    if (kind === 'family') {
      const href = row.href || BIG_XII_FAMILY_HREF
      pushOption(href, row.name || BIG_XII_FAMILY_NAME, {
        kind: 'family',
        entity: familyContextEntity({ calendarRows: [row], tournaments: seasonTournaments }),
      })
      continue
    }
    if (kind === 'tournament' && row.tournament_id != null) {
      const tournament = byId.get(Number(row.tournament_id))
      const href = `/tournaments/${row.tournament_id}`
      pushOption(href, tournament?.name || row.name || `Tournament ${row.tournament_id}`, {
        kind: 'tournament',
        tournamentId: row.tournament_id,
        entity: tournament,
      })
      continue
    }
    if (kind === 'playoffs') {
      const playoffs = seasonTournaments.filter(isPlayoffTournament).sort(compareRuntimeOrder)
      if (playoffs.length) {
        for (const tournament of playoffs) {
          pushOption(
            `/tournaments/${tournament.id}`,
            tournament.name || `Playoffs ${tournament.id}`,
            { kind: 'playoffs', tournamentId: tournament.id },
          )
        }
      } else {
        pushOption(row.href || '/tournaments?scope=playoffs', row.name || 'Playoffs', {
          kind: 'playoffs',
        })
      }
      continue
    }
    if (kind === 'gac') {
      const gac = seasonTournaments.filter(isGacTournament).sort(compareRuntimeOrder)
      if (gac.length) {
        for (const tournament of gac) {
          pushOption(`/tournaments/${tournament.id}`, tournament.name || 'GAC', {
            kind: 'gac',
            tournamentId: tournament.id,
          })
        }
      } else if (row.href) {
        pushOption(row.href, row.name || 'GAC', { kind: 'gac' })
      }
    }
  }

  appendCurrentTournamentOption({
    options,
    seen,
    year,
    currentTournament,
    currentHref,
    currentLabel,
    anySeasonById,
  })

  return options
}

/**
 * Active calendar event href for pages without an object context.
 */
export function activeContextSwitcherValue({ calendarRows = [], options = [] } = {}) {
  const current = (calendarRows || []).find((row) => row.current)
  if (current?.kind === 'league') {
    const leagueOption = options.find((row) => row.kind === 'league')
    return leagueOption?.value || '/leagues'
  }
  if (current?.tournament_id != null) {
    return `/tournaments/${current.tournament_id}`
  }
  if (current?.href) {
    return current.href
  }
  return options[0]?.value || '/leagues'
}

export function hasResolvableLogo(entity) {
  if (!entity) return false
  if (entity.logo_path) return true
  const paths = entity.logo_paths
  if (!paths || typeof paths !== 'object') return false
  return Boolean(paths.main || paths.insig || paths.small || paths.wordmark)
}

/**
 * Entity for LogoBadge when Big XII family is selected / current (SIM-457).
 * Prefers calendar family row logo fields; falls back to a season tournament mark.
 */
export function familyContextEntity({ calendarRows = [], tournaments = [] } = {}) {
  const familyRow = (calendarRows || []).find((row) => String(row?.kind || '').toLowerCase() === 'family')
  if (hasResolvableLogo(familyRow)) {
    return {
      name: familyRow.name || BIG_XII_FAMILY_NAME,
      abbreviation: familyRow.abbreviation || BIG_XII_FAMILY_LOGO_ABBR,
      logo_path: familyRow.logo_path,
      logo_paths: familyRow.logo_paths,
      logo_missing: familyRow.logo_missing,
      color_primary: familyRow.color_primary,
      color_secondary: familyRow.color_secondary,
    }
  }
  const familyTournament = (tournaments || []).find((row) => {
    const key = String(row?.family_key || '').toLowerCase()
    return key === 'wbl' || key === 'bigxii' || String(row?.type || '').toLowerCase() === 'wbl'
  })
  if (hasResolvableLogo(familyTournament)) {
    return {
      name: familyRow?.name || BIG_XII_FAMILY_NAME,
      abbreviation: BIG_XII_FAMILY_LOGO_ABBR,
      logo_path: familyTournament.logo_path,
      logo_paths: familyTournament.logo_paths,
      logo_missing: familyTournament.logo_missing,
      color_primary: familyTournament.color_primary,
      color_secondary: familyTournament.color_secondary,
    }
  }
  return {
    name: familyRow?.name || BIG_XII_FAMILY_NAME,
    abbreviation: BIG_XII_FAMILY_LOGO_ABBR,
  }
}
