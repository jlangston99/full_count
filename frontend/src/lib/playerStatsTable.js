/*
 * FILE GUIDE — playerStatsTable.js
 * What this is: One player Stats table — league seasons, tournament events, and one split.
 * What the user sees: Checked leagues and tournaments, a year window, and two career totals.
 * API endpoints: None. Rows come from GET /api/players/:id.
 */

import { PLAYER_SPLIT_OPTIONS, resolvePlayerSplit, splitToStoreParts } from './statFilters.js'

const SUM_KEYS = [
  'games',
  'pa',
  'ab',
  'hits',
  'doubles',
  'triples',
  'hr',
  'runs',
  'rbi',
  'bb',
  'so',
  'sb',
  'cs',
  'hbp',
  'sf',
  'gdp',
  'errors',
  'putouts',
  'assists',
  'double_plays',
  'ph',
  'pr',
  'w',
  'l',
  'sv',
  'hld',
  'bs',
  'cg',
  'sho',
  'qs',
  'gf',
  'irs',
  'gs',
  'h',
  'er',
  'runs_allowed',
  'hr_allowed',
  'bb_allowed',
]

/**
 * Baseball innings (5.1 = 5 and one out) as outs, so totals do not treat .1 as a tenth.
 */
export function ipToOuts(ip) {
  const value = Number(ip)
  if (!Number.isFinite(value) || value <= 0) {
    return 0
  }
  const whole = Math.floor(value + 1e-9)
  const tenths = Math.round((value - whole) * 10)
  return whole * 3 + Math.min(Math.max(tenths, 0), 2)
}

/**
 * Outs back to a one-decimal innings figure.
 */
export function outsToIp(outs) {
  const safe = Math.max(0, Math.round(Number(outs) || 0))
  const whole = Math.floor(safe / 3)
  return whole + (safe % 3) / 10
}

function num(value) {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

function readParam(searchParams, key) {
  if (!searchParams) {
    return null
  }
  if (typeof searchParams.get === 'function') {
    return searchParams.get(key)
  }
  const value = searchParams[key]
  return value == null ? null : String(value)
}

function parseYear(value) {
  if (value == null || value === '') {
    return null
  }
  const parsed = Number(value)
  return Number.isInteger(parsed) ? parsed : null
}

/**
 * null means every id is included. An empty set means none.
 */
function parseIdSelection(value) {
  if (value == null || value === '') {
    return null
  }
  if (value === 'none') {
    return new Set()
  }
  return new Set(
    value
      .split(',')
      .map((part) => part.trim())
      .filter(Boolean),
  )
}

function writeSelection(params, key, selection) {
  if (selection == null) {
    params.delete(key)
    return
  }
  if (selection.size === 0) {
    params.set(key, 'none')
    return
  }
  params.set(key, [...selection].join(','))
}

/**
 * Tournament checkbox identity. A trailing season year is the same event, not a new filter.
 */
export function tournamentFilterKey(row) {
  const raw = String(row?.tournament_abbreviation || row?.tournament_name || '').trim()
  const stripped = raw.replace(/\s+(19|20)\d{2}$/, '').trim()
  return stripped || String(row?.tournament_id ?? '')
}

function isSelected(selection, id) {
  if (selection == null) {
    return true
  }
  return selection.has(String(id ?? 'none'))
}

/**
 * Read the player Stats filters from the page URL.
 */
export function parsePlayerStatFilters(searchParams) {
  return {
    split: resolvePlayerSplit(readParam(searchParams, 'split') || ''),
    yearFrom: parseYear(readParam(searchParams, 'yearFrom')),
    yearTo: parseYear(readParam(searchParams, 'yearTo')),
    leagues: parseIdSelection(readParam(searchParams, 'leagues')),
    tournaments: parseIdSelection(readParam(searchParams, 'tournaments')),
  }
}

/**
 * Write player Stats filters. Year fields that match the career defaults stay off the URL.
 */
export function writePlayerStatFilters(params, filters, { bounds } = {}) {
  const next = filters || {}
  if (next.split) {
    params.set('split', next.split)
  } else {
    params.delete('split')
  }

  const startDefault = bounds?.start
  const endDefault = bounds?.end
  if (next.yearFrom != null && next.yearFrom !== startDefault) {
    params.set('yearFrom', String(next.yearFrom))
  } else {
    params.delete('yearFrom')
  }
  if (next.yearTo != null && next.yearTo !== endDefault) {
    params.set('yearTo', String(next.yearTo))
  } else {
    params.delete('yearTo')
  }

  writeSelection(params, 'leagues', next.leagues)
  writeSelection(params, 'tournaments', next.tournaments)
  return params
}

/**
 * Next checkbox set after one league or tournament is toggled. null means all of them.
 */
export function selectionAfterToggle(selection, items, id, checked) {
  const allIds = (items || []).map((item) => String(item.id ?? 'none'))
  const current = selection == null ? new Set(allIds) : new Set(selection)
  const key = String(id ?? 'none')
  if (checked) {
    current.add(key)
  } else {
    current.delete(key)
  }
  if (allIds.length > 0 && allIds.every((itemId) => current.has(itemId))) {
    return null
  }
  return current
}

/**
 * True when the line has games, plate appearances, or innings — not a 0–0 placeholder.
 */
export function rowHasPlayingTime(row) {
  return num(row?.games) > 0 || num(row?.pa) > 0 || ipToOuts(row?.ip) > 0 || num(row?.gs) > 0
}

/**
 * Career window. Start is the first played season. End is the last, or the
 * live season when the player is still active.
 */
export function careerYearBounds(careerStats, tournamentStats, { currentSeason, retired = false } = {}) {
  const years = []
  for (const row of [...(careerStats || []), ...(tournamentStats || [])]) {
    if (!rowHasPlayingTime(row)) {
      continue
    }
    const season = Number(row?.season)
    if (Number.isFinite(season)) {
      years.push(season)
    }
  }
  const current = Number(currentSeason)
  if (!years.length) {
    const fallback = Number.isFinite(current) ? current : new Date().getFullYear()
    return { start: fallback, end: fallback }
  }
  const start = Math.min(...years)
  const careerEnd = Math.max(...years)
  const end = retired || !Number.isFinite(current) ? careerEnd : Math.max(careerEnd, current)
  return { start, end }
}

function collectCompetitions(careerStats, tournamentStats) {
  const leagues = new Map()
  for (const row of careerStats || []) {
    const id = row?.league_id ?? 'none'
    if (!leagues.has(String(id))) {
      leagues.set(String(id), {
        id,
        label: row?.league_abbreviation || row?.league_name || 'League',
        title: row?.league_name || row?.league_abbreviation || 'League',
      })
    }
  }
  const tournaments = new Map()
  for (const row of tournamentStats || []) {
    const id = tournamentFilterKey(row)
    if (!id || tournaments.has(id)) {
      continue
    }
    tournaments.set(id, {
      id,
      label: id,
      title: row?.tournament_name || id,
    })
  }
  const byLabel = (left, right) => String(left.label).localeCompare(String(right.label))
  return {
    leagues: [...leagues.values()].sort(byLabel),
    tournaments: [...tournaments.values()].sort(byLabel),
  }
}

function ratesFromCounts(row) {
  const ab = num(row.ab)
  const hits = num(row.hits)
  const doubles = num(row.doubles)
  const triples = num(row.triples)
  const hr = num(row.hr)
  const bb = num(row.bb)
  const hbp = num(row.hbp)
  const sf = num(row.sf)
  const singles = hits - doubles - triples - hr
  const totalBases = singles + doubles * 2 + triples * 3 + hr * 4
  const obpDen = ab + bb + hbp + sf
  const ipOuts = ipToOuts(row.ip)
  const innings = ipOuts / 3
  const er = num(row.er)
  const whipWalks = row.bb_allowed != null ? num(row.bb_allowed) : bb
  const whipHits = num(row.h)
  const obp = obpDen ? (hits + bb + hbp) / obpDen : 0
  const slg = ab ? totalBases / ab : 0
  return {
    avg: ab ? hits / ab : 0,
    obp,
    slg,
    ops: obp + slg,
    era: innings ? (er * 9) / innings : 0,
    whip: innings ? (whipWalks + whipHits) / innings : 0,
  }
}

function strikeoutsForRole(match, role) {
  const batting = num(match?.so)
  const pitching = num(match?.so_pitched)
  if (role === 'pitching') {
    return pitching
  }
  if (role === 'two-way') {
    return batting + pitching
  }
  return batting
}

function walksForRole(match, role) {
  const batting = num(match?.bb)
  const pitching = num(match?.bb_allowed)
  if (role === 'pitching') {
    return pitching
  }
  if (role === 'two-way') {
    return batting + pitching
  }
  return batting
}

function emptySplitNumbers() {
  return {
    games: 0,
    pa: 0,
    ab: 0,
    hits: 0,
    doubles: 0,
    triples: 0,
    hr: 0,
    runs: 0,
    rbi: 0,
    bb: 0,
    so: 0,
    hbp: 0,
    sf: 0,
    ip: 0,
    er: 0,
    h: 0,
    bb_allowed: 0,
    sb: null,
    cs: null,
    gdp: null,
    errors: null,
    putouts: null,
    assists: null,
    double_plays: null,
    ph: null,
    pr: null,
    w: null,
    l: null,
    sv: null,
    hld: null,
    bs: null,
    cg: null,
    sho: null,
    qs: null,
    gf: null,
    irs: null,
    gs: null,
  }
}

function splitOverlay(match, role) {
  const next = {
    ...emptySplitNumbers(),
    games: num(match.games),
    pa: num(match.pa),
    ab: num(match.ab),
    hits: num(match.hits),
    doubles: num(match.doubles),
    triples: num(match.triples),
    hr: num(match.hr),
    runs: num(match.runs),
    rbi: num(match.rbi),
    bb: walksForRole(match, role),
    so: strikeoutsForRole(match, role),
    hbp: num(match.hbp),
    sf: num(match.sf),
    ip: Number(match.ip) || 0,
    er: num(match.er),
    h: num(match.h_allowed),
    bb_allowed: num(match.bb_allowed),
  }
  return { ...next, ...ratesFromCounts(next) }
}

function leagueLine(row, splitRows, split, role) {
  const meta = {
    rowKey: `league:${row.season}:${row.league_id ?? 'none'}:${row.team_id ?? 'none'}`,
    rowKind: 'line',
    lineKind: 'league',
    competitionId: row.league_id ?? 'none',
    competitionLabel: row.league_abbreviation || row.league_name || 'League',
    competitionTitle: row.league_name || '',
    competitionHref: row.league_id ? `/leagues/${row.league_id}` : null,
    teamLabel: row.team_abbreviation || row.team_name || null,
    statsHidden: false,
    splitApplied: Boolean(split),
  }
  if (!split) {
    return { ...row, ...meta }
  }
  const parts = splitToStoreParts(split)
  const match = (splitRows || []).find(
    (item) => item.split_type === parts?.split_type && item.split_value === parts?.split_value,
  )
  const overlay = match ? splitOverlay(match, role) : { ...emptySplitNumbers(), ...ratesFromCounts(emptySplitNumbers()) }
  return {
    ...row,
    ...overlay,
    ...meta,
    season: row.season,
    team_id: row.team_id,
  }
}

function tournamentLine(row, splitActive) {
  return {
    ...row,
    rowKey: `tournament:${row.tournament_id}`,
    rowKind: 'line',
    lineKind: 'tournament',
    competitionId: tournamentFilterKey(row),
    competitionLabel: row.tournament_abbreviation || row.tournament_name || `Tournament ${row.tournament_id}`,
    competitionTitle: row.tournament_name || '',
    competitionHref: row.tournament_id ? `/tournaments/${row.tournament_id}` : null,
    teamLabel: row.team_abbreviation || row.team_name || null,
    // Splits are league games only. Keep the event row, and leave its numbers off this line.
    statsHidden: splitActive,
    splitApplied: splitActive,
  }
}

function teamDisplayLabel(row) {
  return row?.teamLabel || row?.team_abbreviation || row?.team_name || (row?.team_id != null ? `Team ${row.team_id}` : '')
}

/**
 * Career totals split by club and national team, Baseball-Reference "with X" style.
 */
function withTeamRows(lines, { splitApplied }) {
  const buckets = new Map()
  for (const row of lines || []) {
    if (row.statsHidden || row.team_id == null || !rowHasPlayingTime(row)) {
      continue
    }
    const national = Boolean(row.is_national)
    const key = `${national ? 'nt' : 'club'}:${row.team_id}`
    const existing = buckets.get(key)
    if (!existing) {
      buckets.set(key, {
        team_id: row.team_id,
        is_national: national,
        teamLabel: teamDisplayLabel(row),
        rows: [row],
      })
    } else {
      existing.rows.push(row)
      if (!existing.teamLabel) {
        existing.teamLabel = teamDisplayLabel(row)
      }
    }
  }
  const items = [...buckets.values()].sort((left, right) => {
    if (left.is_national !== right.is_national) {
      return left.is_national ? 1 : -1
    }
    return String(left.teamLabel).localeCompare(String(right.teamLabel))
  })
  return items.map((item) => {
    const total = summarize(item.rows, {
      rowKey: `with:${item.is_national ? 'nt' : 'club'}:${item.team_id}`,
      seasonLabel: `with ${item.teamLabel}`,
      competitionLabel: item.is_national ? 'National team' : 'Club',
      splitApplied,
    })
    return {
      ...total,
      rowKind: 'with',
      team_id: item.team_id,
      teamLabel: item.teamLabel,
      is_national: item.is_national,
    }
  })
}

function summarize(rows, { rowKey, seasonLabel, competitionLabel, splitApplied }) {
  const countable = rows.filter((row) => !row.statsHidden)
  const total = {
    rowKey,
    rowKind: 'total',
    lineKind: 'total',
    season: seasonLabel,
    competitionLabel,
    competitionHref: null,
    team_id: null,
    teamLabel: null,
    splitApplied,
    statsHidden: false,
  }
  for (const key of SUM_KEYS) {
    let seen = false
    let sum = 0
    for (const row of countable) {
      if (row[key] == null || row[key] === '') {
        continue
      }
      seen = true
      sum += num(row[key])
    }
    // bb_allowed is the pitching-walk split. Leave it empty on a full line so WHIP uses bb.
    total[key] = seen ? sum : key === 'bb_allowed' || splitApplied ? null : 0
  }
  total.ip = outsToIp(countable.reduce((sum, row) => sum + ipToOuts(row.ip), 0))
  return { ...total, ...ratesFromCounts(total) }
}

/**
 * League seasons and tournament events in one list, plus filtered and full career totals.
 * A split replaces league counting stats only. Home+away and vs L+vs R are not combined.
 */
export function buildPlayerStatTable({
  careerStats = [],
  tournamentStats = [],
  splitStats = [],
  filters = {},
  bounds = { start: null, end: null },
  role = 'batting',
} = {}) {
  const playedCareer = (careerStats || []).filter(rowHasPlayingTime)
  const playedTournaments = (tournamentStats || []).filter(rowHasPlayingTime)
  const competitions = collectCompetitions(playedCareer, playedTournaments)
  const split = resolvePlayerSplit(filters.split || '')
  const startDefault = bounds.start
  const endDefault = bounds.end
  const start = filters.yearFrom ?? startDefault
  const end = filters.yearTo ?? endDefault
  const yearsOk = start == null || end == null || start <= end
  const splitLabel = PLAYER_SPLIT_OPTIONS.find((option) => option.value === split)?.label || 'All'

  const splitBySeason = new Map()
  for (const row of splitStats || []) {
    const season = Number(row.season)
    const list = splitBySeason.get(season) || []
    list.push(row)
    splitBySeason.set(season, list)
  }

  const leagueLines = playedCareer.map((row) =>
    leagueLine(row, splitBySeason.get(Number(row.season)) || [], split, role),
  )
  const tournamentLines = playedTournaments.map((row) => tournamentLine(row, Boolean(split)))
  const allLines = [...leagueLines, ...tournamentLines]

  const inWindow = (row) => {
    if (!yearsOk) {
      return false
    }
    const season = Number(row.season)
    if (!Number.isFinite(season)) {
      return false
    }
    if (start != null && season < start) {
      return false
    }
    if (end != null && season > end) {
      return false
    }
    return true
  }

  const body = allLines
    .filter((row) => {
      if (!inWindow(row)) {
        return false
      }
      if (row.lineKind === 'tournament') {
        return isSelected(filters.tournaments, row.competitionId)
      }
      return isSelected(filters.leagues, row.competitionId)
    })
    .sort((left, right) => {
      const seasonGap = Number(right.season) - Number(left.season)
      if (seasonGap !== 0) {
        return seasonGap
      }
      if (left.lineKind !== right.lineKind) {
        return left.lineKind === 'league' ? -1 : 1
      }
      return String(left.competitionLabel).localeCompare(String(right.competitionLabel))
    })

  const filtered = summarize(body, {
    rowKey: 'total-filtered',
    seasonLabel: 'Filtered',
    competitionLabel: `${splitLabel} · with filters`,
    splitApplied: Boolean(split),
  })
  const career = summarize(allLines, {
    rowKey: 'total-career',
    seasonLabel: 'Career',
    competitionLabel: `${splitLabel} · career`,
    splitApplied: Boolean(split),
  })
  const withRows = withTeamRows(allLines, { splitApplied: Boolean(split) })

  const hasSource = allLines.length > 0
  return {
    competitions,
    split,
    splitLabel,
    years: { start, end, startDefault, endDefault, ok: yearsOk },
    body,
    totals: hasSource ? [filtered, career] : [],
    rows: hasSource ? [...body, filtered, career, ...withRows] : [],
  }
}
