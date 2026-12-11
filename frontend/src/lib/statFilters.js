/*
 * FILE GUIDE — statFilters.js
 * What this is: Shared URL-driven filter model for leaderboards, player, and team views.
 * What the user sees: Split / day range / position / qualified state that survives navigation.
 * API endpoints: Builds query params for /api/leaderboards/* (split, from, to, position, mins).
 */

import { isoFromSimDay, normalizeSimDayParam, SIM_EPOCH_YEAR } from './format.js'

/** Default volume floors when qualified mode is on. */
export const DEFAULT_MIN_PA = 50
export const DEFAULT_MIN_IP = 5

/** URL keys owned by the shared filter bar (plus minPa / minIp). */
export const STAT_FILTER_PARAM_KEYS = [
  'split',
  'from',
  'to',
  'position',
  'qualified',
  'minPa',
  'minIp',
  'leaguePlay',
  'tourneyPlay',
  'ntPlay',
  'parkAdjusted',
]

export const SPLIT_OPTIONS = [
  { value: '', label: 'All' },
  { value: 'home', label: 'Home' },
  { value: 'away', label: 'Away' },
  { value: 'vsL', label: 'vs LHP' },
  { value: 'vsR', label: 'vs RHP' },
]

/**
 * Player Stats page cycles these in one dropdown. All is the season line.
 * Home/away and vs L/R are separate families and are never added together.
 */
export const PLAYER_SPLIT_OPTIONS = [
  { value: '', label: 'All' },
  { value: 'home', label: 'Home' },
  { value: 'away', label: 'Away' },
  { value: 'vsL', label: 'vs L' },
  { value: 'vsR', label: 'vs R' },
]

export const POSITION_OPTIONS = [
  { value: '', label: 'All positions' },
  { value: 'C', label: 'C' },
  { value: '1B', label: '1B' },
  { value: '2B', label: '2B' },
  { value: '3B', label: '3B' },
  { value: 'SS', label: 'SS' },
  { value: 'LF', label: 'LF' },
  { value: 'CF', label: 'CF' },
  { value: 'RF', label: 'RF' },
  { value: 'DH', label: 'DH' },
  { value: 'SP', label: 'SP' },
  { value: 'RP', label: 'RP' },
  { value: 'CL', label: 'CL' },
]

const VALID_SPLITS = new Set(SPLIT_OPTIONS.map((item) => item.value))

/**
 * True when a vs-hand split is combined with a day range (unsupported).
 */
export function isInvalidSplitDateCombo(filters) {
  const split = filters?.split || ''
  if (split !== 'vsL' && split !== 'vsR') {
    return false
  }
  return Boolean(filters?.from || filters?.to)
}

/**
 * Human-readable empty/invalid filter messaging for the UI.
 */
export function describeStatFilterState(filters) {
  if (isInvalidSplitDateCombo(filters)) {
    return {
      ok: false,
      empty: true,
      message:
        'vs L/R splits are season totals and cannot be combined with a day range. Clear From/To or pick Home/Away/All.',
    }
  }
  if (filters?.from && filters?.to) {
    const fromDay = Number(normalizeSimDayParam(filters.from))
    const toDay = Number(normalizeSimDayParam(filters.to))
    if (Number.isFinite(fromDay) && Number.isFinite(toDay) && fromDay > toDay) {
      return {
        ok: false,
        empty: true,
        message: 'From day is after To day. Adjust the range to see results.',
      }
    }
  }
  if (filters?.split && !VALID_SPLITS.has(filters.split)) {
    return {
      ok: false,
      empty: true,
      message: `Unknown split “${filters.split}”. Choose All, Home, Away, vs LHP, or vs RHP.`,
    }
  }
  return { ok: true, empty: false, message: null }
}

/**
 * Parse shared stat filters from URLSearchParams (or a plain object with .get).
 */
export function parseStatFilters(searchParams, { defaults = {} } = {}) {
  const get = (key) => {
    if (!searchParams) {
      return null
    }
    if (typeof searchParams.get === 'function') {
      return searchParams.get(key)
    }
    const value = searchParams[key]
    return value == null ? null : String(value)
  }

  const split = get('split') || ''

  const qualifiedRaw = get('qualified')
  const qualified =
    qualifiedRaw == null || qualifiedRaw === ''
      ? defaults.qualified !== false
      : qualifiedRaw !== '0' && qualifiedRaw !== 'false'

  const minPaRaw = get('minPa')
  const minIpRaw = get('minIp')
  let minPa = Number(minPaRaw != null && minPaRaw !== '' ? minPaRaw : defaults.minPa ?? DEFAULT_MIN_PA)
  let minIp = Number(minIpRaw != null && minIpRaw !== '' ? minIpRaw : defaults.minIp ?? DEFAULT_MIN_IP)
  if (!Number.isFinite(minPa)) {
    minPa = DEFAULT_MIN_PA
  }
  if (!Number.isFinite(minIp)) {
    minIp = DEFAULT_MIN_IP
  }
  if (!qualified) {
    if (minPaRaw == null || minPaRaw === '') {
      minPa = 0
    }
    if (minIpRaw == null || minIpRaw === '') {
      minIp = 0
    }
  }

  const leaguePlay = get('leaguePlay') !== '0'
  const tourneyPlay = get('tourneyPlay') === '1'
  const ntPlay = get('ntPlay') === '1'
  const parkAdjusted = get('parkAdjusted') === '1' || get('parkAdjusted') === 'true'

  return {
    split,
    from: normalizeSimDayParam(get('from') || ''),
    to: normalizeSimDayParam(get('to') || ''),
    position: get('position') || '',
    qualified,
    minPa,
    minIp,
    leaguePlay,
    tourneyPlay,
    ntPlay,
    parkAdjusted,
  }
}

/**
 * Write shared filter fields onto a URLSearchParams instance (mutates).
 */
export function writeStatFiltersToParams(params, filters, { clearPage = false } = {}) {
  const next = filters || {}

  if (next.split) {
    params.set('split', next.split)
  } else {
    params.delete('split')
  }

  if (next.from) {
    params.set('from', next.from)
  } else {
    params.delete('from')
  }

  if (next.to) {
    params.set('to', next.to)
  } else {
    params.delete('to')
  }

  if (next.position) {
    params.set('position', next.position)
  } else {
    params.delete('position')
  }

  if (next.qualified === false) {
    params.set('qualified', '0')
  } else {
    params.delete('qualified')
  }

  if (Number.isFinite(next.minPa)) {
    params.set('minPa', String(next.minPa))
  }
  if (Number.isFinite(next.minIp)) {
    params.set('minIp', String(next.minIp))
  }

  if (next.leaguePlay === false) {
    params.set('leaguePlay', '0')
  } else if (next.leaguePlay === true) {
    params.set('leaguePlay', '1')
  }

  if (next.tourneyPlay === true) {
    params.set('tourneyPlay', '1')
  } else if (next.tourneyPlay === false) {
    params.set('tourneyPlay', '0')
  }

  if (next.ntPlay === true) {
    params.set('ntPlay', '1')
  } else if (next.ntPlay === false) {
    params.set('ntPlay', '0')
  }

  if (next.parkAdjusted) {
    params.set('parkAdjusted', '1')
  } else {
    params.delete('parkAdjusted')
  }

  if (clearPage) {
    params.delete('page')
  }
  return params
}

/**
 * Serialize only the shared filter keys for cross-page links.
 */
export function serializeStatFilterQuery(filters) {
  const params = new URLSearchParams()
  writeStatFiltersToParams(params, filters)
  return params.toString()
}

/**
 * Player-page label for a stored split row. vs L/R is pitcher hand for hitters
 * and batter hand for pitchers; both use the same vs L / vs R wording.
 */
export function splitDisplayLabel(row) {
  if (row?.split_type === 'home_away') {
    if (row.split_value === 'home') return 'Home'
    if (row.split_value === 'away') return 'Away'
  }
  if (row?.split_type === 'vs_hand' && row.split_value) {
    return `vs ${row.split_value}`
  }
  return [row?.split_type, row?.split_value].filter(Boolean).join(' ') || '—'
}

/**
 * True when the engine has written PO/A/DP (null means those games predate fielding).
 */
export function fieldingStatsRecorded(rows) {
  return (Array.isArray(rows) ? rows : []).some(
    (row) => row?.putouts != null || row?.assists != null || row?.double_plays != null,
  )
}

/**
 * Split shown on a player page. An empty or unknown URL value is the full line.
 */
export function resolvePlayerSplit(split) {
  if (!split) {
    return ''
  }
  return PLAYER_SPLIT_OPTIONS.some((item) => item.value === split) ? split : ''
}

/**
 * Move one step through Home → Away → vs L → vs R and wrap around.
 */
export function stepPlayerSplit(split, delta) {
  const current = resolvePlayerSplit(split)
  const index = PLAYER_SPLIT_OPTIONS.findIndex((item) => item.value === current)
  const count = PLAYER_SPLIT_OPTIONS.length
  const next = (index + delta + count) % count
  return PLAYER_SPLIT_OPTIONS[next].value
}

export function splitToStoreParts(split) {
  if (split === 'home') {
    return { split_type: 'home_away', split_value: 'home' }
  }
  if (split === 'away') {
    return { split_type: 'home_away', split_value: 'away' }
  }
  if (split === 'vsL') {
    return { split_type: 'vs_hand', split_value: 'L' }
  }
  if (split === 'vsR') {
    return { split_type: 'vs_hand', split_value: 'R' }
  }
  return null
}

/**
 * Year bounds from leftover ISO from/to (``YYYY-MM-DD``). Day numbers do not imply a year.
 */
export function yearsFromDateRange(from, to) {
  const years = []
  if (from && /^\d{4}-\d{2}-\d{2}/.test(from)) {
    years.push(Number(from.slice(0, 4)))
  }
  if (to && /^\d{4}-\d{2}-\d{2}/.test(to)) {
    years.push(Number(to.slice(0, 4)))
  }
  if (!years.length) {
    return null
  }
  const lo = Math.min(...years)
  const hi = Math.max(...years)
  return { lo, hi }
}

/**
 * Convert a Day-X filter to the ISO date the leaderboard API still stores.
 */
export function simDayFilterToIso(value, year = SIM_EPOCH_YEAR) {
  if (!value) {
    return ''
  }
  const text = String(value).trim()
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    return text
  }
  const day = Number(normalizeSimDayParam(text))
  if (!Number.isFinite(day) || day < 1) {
    return ''
  }
  return isoFromSimDay(year, day)
}

/**
 * Filter player split_stats rows with the shared model (client-side).
 */
export function filterSplitStatRows(rows, filters) {
  const state = describeStatFilterState(filters)
  if (!state.ok) {
    return []
  }
  const list = Array.isArray(rows) ? rows : []
  const parts = splitToStoreParts(filters?.split)
  const yearBounds = yearsFromDateRange(filters?.from, filters?.to)
  const minPa = filters?.qualified === false ? filters?.minPa ?? 0 : filters?.minPa ?? DEFAULT_MIN_PA

  return list.filter((row) => {
    if (parts) {
      if (row.split_type !== parts.split_type || row.split_value !== parts.split_value) {
        return false
      }
    }
    if (yearBounds) {
      const season = Number(row.season)
      if (!Number.isFinite(season) || season < yearBounds.lo || season > yearBounds.hi) {
        return false
      }
    }
    if (Number.isFinite(minPa) && minPa > 0 && Number(row.pa || 0) < minPa) {
      return false
    }
    return true
  })
}

/**
 * Filter season/career-style rows by year bounds, position, and PA/IP floors.
 */
export function filterStatLines(rows, filters, { side = 'batting' } = {}) {
  const state = describeStatFilterState(filters)
  if (!state.ok) {
    return []
  }
  const list = Array.isArray(rows) ? rows : []
  const yearBounds = yearsFromDateRange(filters?.from, filters?.to)
  const position = filters?.position || ''
  const minPa = filters?.minPa ?? 0
  const minIp = filters?.minIp ?? 0

  return list.filter((row) => {
    if (position && row.position && row.position !== position) {
      return false
    }
    if (yearBounds && row.season != null) {
      const season = Number(row.season)
      if (!Number.isFinite(season) || season < yearBounds.lo || season > yearBounds.hi) {
        return false
      }
    }
    if (side === 'batting' && minPa > 0 && Number(row.pa ?? row.ab ?? 0) < minPa) {
      return false
    }
    if (side === 'pitching' && minIp > 0 && Number(row.ip || 0) < minIp) {
      return false
    }
    return true
  })
}

/**
 * Append shared filter params onto an existing leaderboard API query builder result.
 */
export function appendStatFiltersToLeaderboardQuery(queryString, filters) {
  const params = new URLSearchParams(queryString || '')
  if (filters?.split) {
    params.set('split', filters.split)
  } else {
    params.delete('split')
  }
  if (filters?.from) {
    params.set('from_date', simDayFilterToIso(filters.from))
  } else {
    params.delete('from_date')
  }
  if (filters?.to) {
    params.set('to_date', simDayFilterToIso(filters.to))
  } else {
    params.delete('to_date')
  }
  if (filters?.position) {
    params.set('position', filters.position)
  } else {
    params.delete('position')
  }
  return params.toString()
}
