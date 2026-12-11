/*
 * FILE GUIDE — leaderboards.js
 * What this is: Shared batting/pitching leaderboard stat definitions and query builders.
 * What the user sees: Stat labels and values on Leaderboards pages.
 * API endpoints: None (builds query strings for /api/leaderboards/*)
 */

import { formatDecimal, SIM_EPOCH_YEAR } from './format.js'
import { simDayFilterToIso } from './statFilters.js'

export const BATTING_STATS = [
  { value: 'ops_plus', label: 'OPS+', digits: 0 },
  { value: 'wrc_plus', label: 'wRC+', digits: 0 },
  { value: 'woba', label: 'wOBA', digits: 3 },
  { value: 'avg', label: 'AVG', digits: 3 },
  { value: 'obp', label: 'OBP', digits: 3 },
  { value: 'slg', label: 'SLG', digits: 3 },
  { value: 'iso', label: 'ISO', digits: 3 },
  { value: 'babip', label: 'BABIP', digits: 3 },
  { value: 'hr', label: 'HR', digits: 0 },
  { value: 'runs', label: 'R', digits: 0 },
  { value: 'rbi', label: 'RBI', digits: 0 },
  { value: 'hits', label: 'H', digits: 0 },
  { value: 'bb_pct', label: 'BB%', digits: 1 },
  { value: 'k_pct', label: 'K%', digits: 1 },
  { value: 'pa', label: 'PA', digits: 0 },
  { value: 'gdp', label: 'GIDP', digits: 0 },
  { value: 'sf', label: 'SF', digits: 0 },
  { value: 'hbp', label: 'HBP', digits: 0 },
  { value: 'ph', label: 'PH', digits: 0 },
]

export const PITCHING_STATS = [
  { value: 'era_plus', label: 'ERA+', digits: 0 },
  { value: 'era', label: 'ERA', digits: 2, ascending: true },
  { value: 'fip', label: 'FIP', digits: 2, ascending: true },
  { value: 'fip_minus', label: 'FIP-', digits: 0 },
  { value: 'whip', label: 'WHIP', digits: 2, ascending: true },
  { value: 'k9', label: 'K/9', digits: 2 },
  { value: 'bb9', label: 'BB/9', digits: 2, ascending: true },
  { value: 'ra', label: 'RA', digits: 2, ascending: true },
  { value: 'so', label: 'SO', digits: 0 },
  { value: 'ip', label: 'IP', digits: 1 },
  { value: 'w', label: 'W', digits: 0 },
  { value: 'sv', label: 'SV', digits: 0 },
  { value: 'hld', label: 'HLD', digits: 0 },
  { value: 'bs', label: 'BS', digits: 0 },
  { value: 'cg', label: 'CG', digits: 0 },
  { value: 'sho', label: 'SHO', digits: 0 },
  { value: 'qs', label: 'QS', digits: 0 },
  { value: 'gf', label: 'GF', digits: 0 },
  { value: 'irs', label: 'IRS', digits: 0 },
]

export const PITCHING_ASC_STATS = new Set(
  PITCHING_STATS.filter((item) => item.ascending).map((item) => item.value),
)

/**
 * Format a leaderboard cell value for display.
 */
export function formatLeaderStat(value, digits = 0) {
  if (value === null || value === undefined || value === '') {
    return '—'
  }
  if (digits <= 0) {
    return String(Math.round(Number(value) || 0))
  }
  return formatDecimal(value, digits)
}

/**
 * Sort rows by a leaderboard stat.
 */
export function sortLeaders(rows, stat, ascending = false) {
  const list = Array.isArray(rows) ? [...rows] : []
  list.sort((left, right) => {
    const a = Number(left?.[stat] ?? 0) || 0
    const b = Number(right?.[stat] ?? 0) || 0
    return ascending ? a - b : b - a
  })
  return list
}

/**
 * Normalize paginated or legacy array leaderboard payloads.
 */
export function leaderboardItems(payload) {
  if (!payload) {
    return []
  }
  if (Array.isArray(payload)) {
    return payload
  }
  return Array.isArray(payload.items) ? payload.items : []
}

/**
 * Build leaderboard API query string from shared filter state.
 */
export function buildLeaderboardQuery({
  side,
  seasons,
  leagueIds,
  tournamentIds,
  includeLeague,
  includeTournament,
  includeNt = false,
  splitCompetitions = false,
  minPa,
  minIp,
  stat,
  limit,
  offset = 0,
  split = '',
  from = '',
  to = '',
  position = '',
  parkAdjusted = false,
}) {
  const params = new URLSearchParams()
  if (seasons?.length) {
    params.set('seasons', seasons.join(','))
  }
  params.set('include_league', includeLeague ? 'true' : 'false')
  params.set('include_tournament', includeTournament ? 'true' : 'false')
  if (splitCompetitions) {
    params.set('split_competitions', 'true')
    params.set('include_nt', includeNt ? 'true' : 'false')
  }
  if (includeLeague && leagueIds?.length) {
    params.set('leagues', leagueIds.join(','))
  }
  if ((includeTournament || includeNt) && tournamentIds?.length) {
    params.set('tournaments', tournamentIds.join(','))
  }
  if (side === 'batting') {
    params.set('min_pa', String(minPa ?? 1))
  } else {
    params.set('min_ip', String(minIp ?? 1))
  }
  if (stat) {
    params.set('stat', stat)
  }
  if (limit != null) {
    params.set('limit', String(limit))
  }
  if (offset) {
    params.set('offset', String(offset))
  }
  if (split) {
    params.set('split', split)
  }
  const year = Array.isArray(seasons) && seasons.length ? Number(seasons[0]) : SIM_EPOCH_YEAR
  if (from) {
    params.set('from_date', simDayFilterToIso(from, year))
  }
  if (to) {
    params.set('to_date', simDayFilterToIso(to, year))
  }
  if (position) {
    params.set('position', position)
  }
  if (parkAdjusted) {
    params.set('park_adjusted', 'true')
  }
  return params.toString()
}

/**
 * Parse a comma-separated id list from the URL.
 */
export function parseIdList(raw) {
  if (!raw) {
    return []
  }
  return raw
    .split(',')
    .map((part) => Number(part.trim()))
    .filter((value) => Number.isFinite(value) && value > 0)
}

/**
 * Encode an id list for the URL (empty → omit).
 */
export function encodeIdList(ids) {
  return (ids || []).filter((value) => Number.isFinite(value)).join(',')
}

/**
 * Stable series key across seasonal editions (abbreviation preferred).
 * Mirrors backend.tournament_recurrence.tournament_identity_key.
 */
export function tournamentIdentityKey(tournament) {
  const abbr = String(tournament?.abbreviation || '').trim()
  const name = String(tournament?.name || '').trim()
  if (abbr) {
    return `abbr:${abbr.toLowerCase()}`
  }
  return `name:${name.toLowerCase()}`
}

/**
 * Checkbox label for a tournament series (abbreviation or name).
 */
export function tournamentBundleLabel(tournament) {
  const label = String(tournament?.abbreviation || tournament?.name || '').trim()
  return label || 'Tournament'
}

/**
 * Parse comma-separated tournament series keys from the URL.
 */
export function parseKeyList(raw) {
  if (!raw) {
    return []
  }
  return raw
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean)
}

/**
 * Encode tournament series keys for the URL.
 */
export function encodeKeyList(keys) {
  return (keys || []).filter(Boolean).join(',')
}

/**
 * Bundle tournament editions by series key (one checkbox per name/abbr).
 */
export function isNationalTournament(tournament) {
  if (!tournament) return false
  return tournament.team_source === 'national' || tournament.type === 'international'
}

export function bundleTournamentsByIdentity(tournaments = []) {
  const byKey = new Map()
  for (const tournament of tournaments) {
    const key = tournamentIdentityKey(tournament)
    if (!key || key === 'abbr:' || key === 'name:') {
      continue
    }
    let bundle = byKey.get(key)
    if (!bundle) {
      bundle = {
        key,
        label: tournamentBundleLabel(tournament),
        ids: [],
        seasons: [],
        national: isNationalTournament(tournament),
      }
      byKey.set(key, bundle)
    }
    if (isNationalTournament(tournament)) {
      bundle.national = true
    }
    bundle.ids.push(tournament.id)
    if (Number.isFinite(tournament.season)) {
      bundle.seasons.push(tournament.season)
    }
  }
  return [...byKey.values()].sort((left, right) =>
    left.label.localeCompare(right.label, undefined, { sensitivity: 'base' }),
  )
}

/**
 * Resolve selected series keys to tournament ids within selected years.
 */
export function resolveTournamentIdsForKeys(tournaments = [], keys = [], yearSet = null) {
  const keySet = new Set(keys)
  if (!keySet.size) {
    return []
  }
  return tournaments
    .filter((tournament) => {
      if (!keySet.has(tournamentIdentityKey(tournament))) {
        return false
      }
      if (yearSet && yearSet.size && !yearSet.has(tournament.season)) {
        return false
      }
      return true
    })
    .map((tournament) => tournament.id)
}

/**
 * Derive series keys from concrete tournament ids (legacy URL compat).
 */
export function tournamentKeysFromIds(tournaments = [], ids = []) {
  const idSet = new Set(ids)
  if (!idSet.size) {
    return []
  }
  const keys = []
  const seen = new Set()
  for (const tournament of tournaments) {
    if (!idSet.has(tournament.id)) {
      continue
    }
    const key = tournamentIdentityKey(tournament)
    if (seen.has(key)) {
      continue
    }
    seen.add(key)
    keys.push(key)
  }
  return keys
}
