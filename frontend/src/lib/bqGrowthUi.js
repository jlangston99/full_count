/*
 * FILE GUIDE — bqGrowthUi.js
 * What this is: Frontend helpers for the BQ growth commissioner panel (SIM-411 / SIM-488).
 * What the user sees: Freeze control and commissioner-authored milestones only.
 */

const BUILTIN_GROUP_DEFS = [
  { id: 'clubs', label: 'Clubs', kinds: new Set(['clubs']) },
  { id: 'events', label: 'Event results', kinds: new Set(['event_result']) },
  { id: 'elo', label: 'National-team Elo', kinds: new Set(['elo']) },
  { id: 'intl', label: 'International', kinds: new Set(['intl_wins']) },
  { id: 'league', label: 'Leagues', kinds: new Set(['found_league']) },
]

/**
 * Commissioner-added (non-builtin) ladder rows.
 */
export function commissionerLadderRows(ladder = []) {
  if (!Array.isArray(ladder)) return []
  return ladder.filter((field) => field && field.builtin === false)
}

/**
 * Built-in / premade ladder rows (kept for tests / API consumers; panel hides them).
 */
export function builtinLadderRows(ladder = []) {
  if (!Array.isArray(ladder)) return []
  return ladder.filter((field) => field && field.builtin === true)
}

/**
 * Group builtin rows (helper retained; SIM-411 UAT no longer lists builtins in the panel).
 */
export function groupBuiltinLadderRows(ladder = []) {
  const builtins = builtinLadderRows(ladder)
  const used = new Set()
  const groups = []
  for (const def of BUILTIN_GROUP_DEFS) {
    const rows = builtins.filter((row) => def.kinds.has(row.kind))
    if (!rows.length) continue
    rows.forEach((row) => used.add(row.key))
    groups.push({ id: def.id, label: def.label, rows })
  }
  const other = builtins.filter((row) => !used.has(row.key))
  if (other.length) {
    groups.push({ id: 'other', label: 'Other', rows: other })
  }
  return groups
}

/**
 * True when Max climb is 0 — milestone climb and leak room are both frozen.
 */
export function isBqGrowthFrozen(growth) {
  return Number(growth?.max_climb) === 0
}

/**
 * Patch that freezes stored BQ growth (no climb, no neighbor leak).
 */
export function freezeBqGrowthPatch() {
  return { max_climb: 0, neighbor_leak: 0 }
}

/**
 * Defaults restored when the commissioner turns Freeze BQ off (historic slow).
 */
export function unfreezeBqGrowthPatch() {
  return { max_climb: 1, neighbor_leak: 0.25 }
}

/**
 * Whether the world opted into built-in milestones (default off).
 */
export function isBqUseBuiltins(flag) {
  return flag === true
}

/**
 * True when source still exposes a BQ growth preset selector surface.
 * Used as a guard so premade preset controls do not return.
 */
export function hasBqGrowthPresetControl(source = '') {
  const text = String(source)
  return (
    /aria-label=["']BQ growth preset["']/i.test(text) ||
    /bq_growth_preset/.test(text) ||
    /<(label)[^>]*>\s*Preset\b/i.test(text)
  )
}
