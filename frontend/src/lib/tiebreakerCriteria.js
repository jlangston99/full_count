/*
 * FILE GUIDE — tiebreakerCriteria.js
 * What this is: Tiebreaker criterion ids, presets, and normalization helpers.
 * What the user sees: Nothing directly; TiebreakerCriteriaEditor renders these.
 * API endpoints: None
 */

export const TIEBREAKER_CRITERIA = [
  { id: 'h2h', label: 'Head-to-head' },
  { id: 'run_diff', label: 'Run differential' },
  { id: 'runs_scored', label: 'Runs scored' },
  { id: 'runs_allowed', label: 'Runs allowed' },
  { id: 'mini_table', label: 'Mini-table (tied teams)' },
  { id: 'game', label: 'Tiebreaker game(s)' },
  { id: 'runs_per_out', label: 'Runs per out' },
  { id: 'runs_allowed_per_ip', label: 'Runs Allowed / Pitching IP' },
  { id: 'runs_scored_per_ab', label: 'Run Scored / At-Bats' },
  { id: 'draw', label: 'Draw' },
]

const CRITERION_ALIASES = {
  seed: 'draw',
}

export const PRESET_DEFAULT_CRITERIA = ['mini_table', 'h2h', 'game']

export const PRESET_NO_GAMES_CRITERIA = [
  'mini_table',
  'h2h',
  'run_diff',
  'runs_scored',
  'runs_allowed_per_ip',
  'runs_scored_per_ab',
  'draw',
]

export const TIEBREAKER_PRESETS = [
  {
    id: 'default',
    label: 'Default',
    criteria: PRESET_DEFAULT_CRITERIA,
    hint: 'Mini Table → H2H → Tiebreaker games (also used when the key is omitted)',
  },
  {
    id: 'no_games',
    label: 'No Games',
    criteria: PRESET_NO_GAMES_CRITERIA,
    hint: 'Stats ladder ending in Draw — no tiebreaker games',
  },
]

const LABEL_BY_ID = Object.fromEntries(TIEBREAKER_CRITERIA.map((row) => [row.id, row.label]))

/**
 * Normalize form value: null/undefined = Default auto ladder; else ordered unique ids.
 * Maps legacy ``seed`` → ``draw``.
 */
export function normalizeTiebreakerList(value) {
  if (!Array.isArray(value)) {
    return null
  }
  const seen = new Set()
  const ordered = []
  for (const item of value) {
    if (typeof item !== 'string') {
      continue
    }
    const id = CRITERION_ALIASES[item] || item
    if (!LABEL_BY_ID[id] || seen.has(id)) {
      continue
    }
    ordered.push(id)
    seen.add(id)
  }
  return ordered.length ? ordered : null
}