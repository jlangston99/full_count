/*
 * FILE GUIDE — standings.js
 * What this is: Standings grouping, qualifier zones, spot markers, and column builders.
 * What the user sees: Tables grouped by division, league, wildcard, or qualifiers.
 * API endpoints: None; works with /api/standings data
 */
// --- Section: Imports ---
import { groupBy } from './format.js'


// --- Section: Constants ---
export const STANDINGS_GROUP_MODES = ['division', 'subleague', 'league', 'qualifiers', 'wildcard']

/** Bold every header and cell in a standings DataTable, including nested labels. */
export const STANDINGS_TABLE_TEXT_CLASS = '[&_th]:font-bold [&_td]:font-bold [&_td_*]:font-bold'

export const STANDINGS_GROUP_LABELS = {
  division: 'By Division',
  subleague: 'By Subleague',
  league: 'By League',
  qualifiers: 'By Qualifiers',
  wildcard: 'By Wildcard',
}

const WILDCARD_GROUP_LABELS = {
  direct_playoff: 'Direct Playoff',
  wildcard: 'Wildcard',
  outside_playoffs: 'Outside Playoffs',
}

const QUALIFIER_TONES = {
  promotion: 'success',
  relegation: 'danger',
  playoff: 'accent',
  wildcard: 'warning',
  qualifier: 'default',
}

/** Primary playoff/clinch markers from postseason entry_config preview. */
const PRIMARY_ADVANCEMENT_MARKERS = new Set(['z', 'y', 'x', 'v'])

/**
 * Live X/WC occupancy for standings club-name suffixes (SIM-369).
 * Prefer API `spot_marker` when set; else derive from advancement_markers /
 * wildcard_group / playoff-wildcard qualifications. Primary beats WC.
 * Promotion `top_n` alone does not grant X.
 */
export function resolveSpotMarker(row = {}) {
  if (row.spot_marker === 'X' || row.spot_marker === 'WC') {
    return row.spot_marker
  }

  const markers = (row.advancement_markers || []).map((marker) => String(marker).toLowerCase())
  if (markers.some((marker) => PRIMARY_ADVANCEMENT_MARKERS.has(marker))) {
    return 'X'
  }
  if (markers.includes('wc')) {
    return 'WC'
  }

  if (row.wildcard_group === 'direct_playoff') {
    return 'X'
  }
  if (row.wildcard_group === 'wildcard') {
    return 'WC'
  }

  const qualifications = row.qualifications || []
  if (qualifications.some((item) => item.direct_playoff || item.rule_type === 'playoff')) {
    return 'X'
  }
  if (qualifications.some((item) => item.wildcard_slot || item.rule_type === 'wildcard')) {
    return 'WC'
  }
  return null
}

export function resolveMovementMarkers(row = {}) {
  const markers = new Set()
  const qualifications = row.qualifications || []
  for (const item of qualifications) {
    if (item.rule_type === 'top_n' || item.category === 'promotion') {
      markers.add('P')
    }
    if (item.rule_type === 'bottom_n' || item.category === 'relegation') {
      markers.add('R')
    }
  }
  const movement = String(row.movement || '').toLowerCase()
  if (movement.includes('promot')) markers.add('P')
  if (movement.includes('releg')) markers.add('R')
  if (row.spot_marker === 'P') markers.add('P')
  if (row.spot_marker === 'R') markers.add('R')
  return [...markers]
}

export function resolveAllSpotMarkers(row = {}) {
  const markers = []
  const primary = resolveSpotMarker(row)
  if (primary) markers.push(primary)
  for (const marker of resolveMovementMarkers(row)) {
    if (!markers.includes(marker)) markers.push(marker)
  }
  return markers
}

/**
 * Club display name with em-dash X/WC suffix (same color as the name in UI).
 */
export function formatClubNameWithSpot(row = {}) {
  const name = row.name || '—'
  const markers = resolveAllSpotMarkers(row)
  if (!markers.length) return name
  return `${name}${markers.map((marker) => `— ${marker}`).join('')}`
}

/**
 * Supported relegation rule types from seed/backend today:
 * top_n, bottom_n, playoff, wildcard, manual.
 * Tournament/GAC qualification paths are not merged here yet.
 */
export function detectStandingsFeatures(rules = []) {
  const hasWildcard = rules.some((rule) => rule.rule_type === 'wildcard')
  const hasQualifiers = rules.some((rule) =>
    ['top_n', 'bottom_n', 'playoff', 'wildcard', 'manual'].includes(rule.rule_type),
  )
  return { hasWildcard, hasQualifiers }
}

/**
 * Which standings grouping tabs are valid for current context.
 */
export function getAvailableGroupModes({ hasQualifiers = false, hasWildcard = false, scopedToLeague = false } = {}) {
  const modes = scopedToLeague ? ['division', 'subleague', 'league'] : ['division', 'subleague', 'league']
  if (hasQualifiers && scopedToLeague) {
    modes.push('qualifiers')
  }
  if (hasWildcard && scopedToLeague) {
    modes.push('wildcard')
  }
  return modes
}

/**
 * Validate group mode or fall back to division/league default.
 */
export function normalizeStandingsGroup(value, options = {}) {
  const allowed = getAvailableGroupModes(options)
  if (allowed.includes(value)) {
    return value
  }
  return options.scopedToLeague ? 'division' : 'league'
}

/**
 * Full division display name: `<League> [<SubLeague>] [<Division>]`.
 * Include subleague only when subleagueCount > 1; division only when divisionCount > 1.
 * Space-separated. When scopedToLeague (already inside one league page), omit the league segment.
 */
export function formatFullDivisionName({
  leagueName,
  subleagueName,
  divisionName,
  subleagueCount = 1,
  divisionCount = 1,
  scopedToLeague = false,
} = {}) {
  const parts = []
  if (!scopedToLeague && leagueName) {
    parts.push(leagueName)
  }
  if (Number(subleagueCount) > 1 && subleagueName) {
    parts.push(subleagueName)
  }
  if (Number(divisionCount) > 1 && divisionName) {
    parts.push(divisionName)
  }
  if (parts.length) {
    return parts.join(' ')
  }
  return divisionName || subleagueName || leagueName || '—'
}

/**
 * Count unique subleagues / divisions for a row's league within a standings set.
 */
export function structureCountsForRow(row = {}, allRows = []) {
  const leagueId = row.league_id
  const peers =
    allRows.length > 0
      ? allRows.filter((candidate) => candidate.league_id === leagueId)
      : [row]
  const subleagueKeys = new Set()
  const divisionKeys = new Set()
  for (const peer of peers) {
    const subKey = peer.subleague_id ?? peer.subleague_name
    if (subKey != null && subKey !== '') {
      subleagueKeys.add(subKey)
    }
    const divKey = peer.division_id ?? peer.division_name
    if (divKey != null && divKey !== '') {
      divisionKeys.add(divKey)
    }
  }
  return {
    subleagueCount: Math.max(1, subleagueKeys.size),
    divisionCount: Math.max(1, divisionKeys.size),
  }
}

/**
 * Human label for a standings row scope (count-based full division name).
 */
export function formatStandingsScopeLabel(
  row,
  { scopedToLeague = false, allRows = [], subleagueCount, divisionCount } = {},
) {
  const counts =
    subleagueCount != null && divisionCount != null
      ? { subleagueCount, divisionCount }
      : structureCountsForRow(row, allRows)

  if (!scopedToLeague && !row.division_name && !row.subleague_name) {
    const leagueName = row.league_name || 'Independent'
    return formatFullDivisionName({
      leagueName,
      divisionName: 'Unassigned',
      subleagueCount: 1,
      divisionCount: 2,
      scopedToLeague: false,
    })
  }

  return formatFullDivisionName({
    leagueName: row.league_name || 'Independent',
    subleagueName: row.subleague_name,
    divisionName: row.division_name,
    scopedToLeague,
    ...counts,
  })
}

/**
 * Key used to bucket rows when grouping standings.
 */
export function getStandingsGroupKey(row, mode, { scopedToLeague = false, allRows = [] } = {}) {
  const leagueLabel = row.league_name || 'Independent'
  const scopeOptions = { scopedToLeague, allRows }

  if (mode === 'league') {
    return scopedToLeague ? null : leagueLabel
  }

  if (mode === 'subleague') {
    const counts = structureCountsForRow(row, allRows)
    if (scopedToLeague) {
      return row.subleague_name || 'League'
    }
    return formatFullDivisionName({
      leagueName: leagueLabel,
      subleagueName: row.subleague_name,
      divisionName: null,
      subleagueCount: counts.subleagueCount,
      divisionCount: 1,
      scopedToLeague: false,
    })
  }

  if (mode === 'wildcard') {
    const wildcardLabel = WILDCARD_GROUP_LABELS[row.wildcard_group] || 'Outside Playoffs'
    const scope = formatStandingsScopeLabel(row, scopeOptions)
    return `${scope} • ${wildcardLabel}`
  }

  return formatStandingsScopeLabel(row, scopeOptions)
}

/**
 * Qualifier zone definitions from the first standings row.
 */
export function getQualifierZones(rows = []) {
  const firstRow = rows.find((row) => Array.isArray(row.qualifier_zones) && row.qualifier_zones.length)
  return firstRow?.qualifier_zones || []
}

/**
 * True if team has a qualification matching the zone rule.
 */
export function teamQualifiesForZone(row, zone) {
  if (!row?.qualifications?.length) {
    return false
  }
  return row.qualifications.some((qualification) => qualification.rule_id === zone.rule_id)
}

/**
 * Pill color tone for a qualifier category.
 */
export function qualifierTone(category) {
  return QUALIFIER_TONES[category] || 'default'
}

/**
 * Column definitions for per-zone in/out qualifier columns.
 */
export function buildQualifierColumnDefs(zones = []) {
  return zones.map((zone) => ({
    key: `qualifier_${zone.rule_id}`,
    header: zone.label,
    sortable: false,
    zone,
  }))
}

/**
 * Classic MLB games-back vs a group's leader: ((Lw−W)+(L−Ll))/2.
 */
export function computeGamesBack(leader, row) {
  if (!leader || !row) {
    return 0
  }
  const leaderWins = leader.wins || 0
  const leaderLosses = leader.losses || 0
  const wins = row.wins || 0
  const losses = row.losses || 0
  return Math.round(((leaderWins - wins) + (losses - leaderLosses)) * 5) / 10
}

/**
 * Recompute games_back vs the W-L leader within a standings group.
 * Tied-for-first records yield 0 (UI shows an em dash).
 */
export function withGroupGamesBack(rows = []) {
  if (!rows.length) {
    return rows
  }
  const leader = [...rows].sort((left, right) => {
    const winDelta = (right.wins || 0) - (left.wins || 0)
    if (winDelta !== 0) {
      return winDelta
    }
    return (left.losses || 0) - (right.losses || 0)
  })[0]
  return rows.map((row) => ({
    ...row,
    games_back: computeGamesBack(leader, row),
  }))
}

/**
 * True when GB should be recomputed vs each visible group leader (division / subleague).
 */
export function shouldRecomputeGroupGamesBack(mode) {
  return mode === 'division' || mode === 'subleague'
}

/**
 * Split standings rows into groups by the selected mode.
 * Division / subleague groups get view-scoped games_back.
 */
export function groupStandingsRows(rows = [], mode = 'division', options = {}) {
  const normalizedMode = normalizeStandingsGroup(mode, options)
  const recomputeGb = shouldRecomputeGroupGamesBack(normalizedMode)
  const scopeOptions = { ...options, allRows: options.allRows || rows }

  if (normalizedMode === 'league' && options.scopedToLeague) {
    return [{ key: null, rows }]
  }

  if (normalizedMode === 'qualifiers') {
    const divisionGroups = groupBy(rows, (row) => getStandingsGroupKey(row, 'division', scopeOptions))
    return Object.entries(divisionGroups).map(([key, groupRows]) => {
      const sorted = [...groupRows].sort(
        (left, right) =>
          (left.division_record_standing || left.division_standing || left.standing || 0) -
          (right.division_record_standing || right.division_standing || right.standing || 0),
      )
      return { key, rows: recomputeGb ? withGroupGamesBack(sorted) : sorted }
    })
  }

  const grouped = groupBy(rows, (row) => getStandingsGroupKey(row, normalizedMode, scopeOptions))
  return Object.entries(grouped).map(([key, groupRows]) => ({
    key,
    rows: recomputeGb ? withGroupGamesBack(groupRows) : groupRows,
  }))
}

/**
 * Add qualifier columns when group mode is qualifiers.
 */
export function buildStandingsColumns(baseColumns = [], { groupMode = 'division', rows = [] } = {}) {
  if (groupMode !== 'qualifiers') {
    return baseColumns
  }

  const rankColumn = {
    key: 'standing',
    header: '#',
    render: (row) =>
      row.division_record_standing || row.division_standing || row.standing || '—',
  }
  const qualifierColumns = buildQualifierColumnDefs(getQualifierZones(rows)).map((column) => ({
    ...column,
    render: (row) => (teamQualifiesForZone(row, column.zone) ? 'in' : 'out'),
  }))
  return [rankColumn, ...baseColumns, ...qualifierColumns]
}
