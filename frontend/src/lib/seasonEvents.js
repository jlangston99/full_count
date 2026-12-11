/*
 * FILE GUIDE — seasonEvents.js
 * What this is: Play-order season desk — named events, not empty phase windows.
 * What the user sees: Calendar rows, the season header, and the next-event label.
 * API endpoints: None. Uses calendar phases plus tournament runtime_order.
 */
import {
  BIG_XII_FAMILY_HREF,
  BIG_XII_FAMILY_NAME,
  WBL_FAMILY_KEY,
  collapseWblDirectoryRows,
} from './tournamentAuthoring.js'

/** Same order as backend PHASE_SEQUENCE. Presentation only. */
export const PHASE_SEQUENCE = [
  'offseason',
  'intl_phase_i',
  'intl_phase_ii',
  'intl_phase_iii',
  'preseason_phase_i',
  'preseason_phase_ii',
  'preseason_phase_iii',
  'league',
  'postseason_i',
  'postseason_ii',
  'gac',
]

const PHASE_INDEX = Object.fromEntries(PHASE_SEQUENCE.map((phase, index) => [phase, index]))
PHASE_INDEX.playoffs = PHASE_INDEX.postseason_i

/** National and preseason cups are one calendar row each. */
const EVENT_PHASES = new Set([
  'intl_phase_i',
  'intl_phase_ii',
  'intl_phase_iii',
  'preseason_phase_i',
  'preseason_phase_ii',
  'preseason_phase_iii',
])

const PLAYOFF_PHASES = new Set(['postseason_i', 'playoffs'])
const GAC_PHASES = new Set(['postseason_ii', 'gac'])

/**
 * Map a legacy phase name onto the current calendar slot.
 */
export function normalizePhase(phase) {
  if (phase === 'playoffs') {
    return 'postseason_i'
  }
  return phase || ''
}

/**
 * Runtime order key: season, phase index, tournament id.
 */
export function runtimeOrder(tournament) {
  if (Array.isArray(tournament?.runtime_order) && tournament.runtime_order.length >= 3) {
    return tournament.runtime_order
  }
  const phase = normalizePhase(tournament?.phase)
  return [
    Number(tournament?.season) || 0,
    PHASE_INDEX[phase] ?? PHASE_SEQUENCE.length,
    Number(tournament?.id) || 0,
  ]
}

/**
 * Ascending play order inside PHASE_SEQUENCE.
 */
export function compareRuntimeOrder(left, right) {
  const leftOrder = runtimeOrder(left)
  const rightOrder = runtimeOrder(right)
  for (let index = 0; index < Math.max(leftOrder.length, rightOrder.length); index += 1) {
    const leftValue = Number(leftOrder[index] ?? 0)
    const rightValue = Number(rightOrder[index] ?? 0)
    if (leftValue !== rightValue) {
      return leftValue < rightValue ? -1 : 1
    }
  }
  return 0
}

/**
 * Directory order: newest season first, then the same play order inside the year.
 */
export function compareDirectoryOrder(left, right) {
  const leftSeason = runtimeOrder(left)[0] ?? 0
  const rightSeason = runtimeOrder(right)[0] ?? 0
  if (leftSeason !== rightSeason) {
    return rightSeason - leftSeason
  }
  return compareRuntimeOrder(left, right)
}

/**
 * Sort a competition directory and roll Big XII into one family row.
 */
export function orderDirectoryRows(rows = []) {
  return collapseWblDirectoryRows([...rows].sort(compareDirectoryOrder))
}

/**
 * First incomplete tournament in a phase, in sim order.
 */
function nextIncomplete(tournaments, season, phases) {
  const year = Number(season)
  const phaseSet = phases instanceof Set ? phases : new Set([phases])
  return [...(tournaments || [])]
    .filter(
      (row) =>
        Number(row.season) === year &&
        phaseSet.has(normalizePhase(row.phase)) &&
        row.status !== 'complete',
    )
    .sort(compareRuntimeOrder)[0] || null
}

/**
 * Stable key for the event the clock is inside.
 */
export function activeEventKey({ season, phase, tournaments = [] } = {}) {
  const normalized = normalizePhase(phase)
  if (normalized === 'offseason') {
    return 'offseason'
  }
  if (normalized === 'league') {
    return 'league'
  }
  if (normalized === 'postseason_i') {
    return 'playoffs'
  }
  if (GAC_PHASES.has(phase) || normalized === 'postseason_ii') {
    return 'gac'
  }
  if (!EVENT_PHASES.has(normalized)) {
    return null
  }
  const next = nextIncomplete(tournaments, season, normalized)
  if (!next) {
    return null
  }
  if (next.family_key === WBL_FAMILY_KEY) {
    return `wbl-${Number(season)}`
  }
  return `tournament-${next.id}`
}

/**
 * Header and sim-bar name for the active event.
 * League and Offseason keep those words. Tournament phases use the event name.
 */
export function activeEventName({ name, season, phase, tournaments = [] } = {}) {
  if (name) {
    return name
  }
  const key = activeEventKey({ season, phase, tournaments })
  if (key === 'offseason') {
    return 'Offseason'
  }
  if (key === 'league') {
    return 'League'
  }
  if (key === 'playoffs') {
    return nextIncomplete(tournaments, season, PLAYOFF_PHASES)?.name || 'Playoffs'
  }
  if (key === 'gac') {
    const next = nextIncomplete(tournaments, season, GAC_PHASES)
    return next?.name || 'GAC'
  }
  if (key?.startsWith('wbl-')) {
    return BIG_XII_FAMILY_NAME
  }
  if (key?.startsWith('tournament-')) {
    const id = Number(key.slice('tournament-'.length))
    return (tournaments || []).find((row) => Number(row.id) === id)?.name || null
  }
  return null
}

/**
 * Prefer an in-progress calendar status, then any open window, then complete.
 */
function blockStatus(rows) {
  const statuses = rows.map((row) => row?.status).filter(Boolean)
  if (statuses.includes('in_progress') || statuses.includes('active')) {
    return 'in_progress'
  }
  const open = statuses.find((status) => status !== 'complete')
  if (open) {
    return open
  }
  if (statuses.includes('complete')) {
    return 'complete'
  }
  return 'pending'
}

/**
 * Ordered season desk: Offseason, each NT/preseason event, League, Playoffs, GAC.
 * Empty international and preseason windows are omitted. Big XII is one row.
 * Playoffs and GAC stay separate blocks.
 */
export function buildSeasonEvents({ season, calendarRows = [], tournaments = [] } = {}) {
  const year = Number(season)
  const calendar = new Map()
  for (const row of calendarRows || []) {
    calendar.set(normalizePhase(row.phase), row)
  }
  const seasonTournaments = (tournaments || []).filter((row) => Number(row.season) === year)
  const events = []

  const offseason = calendar.get('offseason')
  if (offseason) {
    events.push({
      key: 'offseason',
      name: 'Offseason',
      detail: null,
      kind: 'offseason',
      phase: 'offseason',
      status: offseason.status,
      href: '/results/latest',
    })
  }

  const eventTournaments = seasonTournaments
    .filter((row) => EVENT_PHASES.has(normalizePhase(row.phase)))
    .sort(compareRuntimeOrder)
  for (const row of collapseWblDirectoryRows(eventTournaments)) {
    const family = Boolean(row.family_rollup) || row.family_key === WBL_FAMILY_KEY
    events.push({
      key: family ? `wbl-${year}` : `tournament-${row.id}`,
      name: row.name,
      detail: null,
      kind: family ? 'family' : 'tournament',
      phase: normalizePhase(row.phase),
      status: row.status,
      href: row.directory_href || (family ? BIG_XII_FAMILY_HREF : `/tournaments/${row.id}`),
    })
  }

  const league = calendar.get('league')
  if (league) {
    events.push({
      key: 'league',
      name: 'League',
      detail: null,
      kind: 'league',
      phase: 'league',
      status: league.status,
      href: `/standings?season=${year}`,
    })
  }

  const playoffCalendar = calendar.get('postseason_i')
  const playoffTournaments = seasonTournaments.filter((row) => PLAYOFF_PHASES.has(normalizePhase(row.phase)))
  if (playoffCalendar || playoffTournaments.length) {
    events.push({
      key: 'playoffs',
      name: 'Playoffs',
      detail: null,
      kind: 'playoffs',
      phase: 'postseason_i',
      status: blockStatus([playoffCalendar]),
      href: '/tournaments?scope=playoffs',
    })
  }

  const postseasonIi = calendar.get('postseason_ii')
  const gacPhase = calendar.get('gac')
  const gacTournaments = seasonTournaments
    .filter((row) => GAC_PHASES.has(normalizePhase(row.phase)) || row.type === 'gac')
    .sort(compareRuntimeOrder)
  if (postseasonIi || gacPhase || gacTournaments.length) {
    const gacEvent = gacTournaments.find((row) => row.type === 'gac') || gacTournaments[0] || null
    events.push({
      key: 'gac',
      name: 'GAC',
      detail: gacEvent && gacEvent.name !== 'GAC' ? gacEvent.name : null,
      kind: 'gac',
      phase: 'gac',
      status: blockStatus([postseasonIi, gacPhase]),
      href: gacEvent ? `/tournaments/${gacEvent.id}` : `/tournaments?season=${year}`,
    })
  }

  return events
}
