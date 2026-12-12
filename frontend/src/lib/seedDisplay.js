/*
 * FILE GUIDE — seedDisplay.js
 * What this is: Bracket/entrant seed badge helpers.
 * What the user sees: Numeric #seeds on true-rank brackets; A1/B3 labels on pool-seeded cups.
 * API endpoints: Reads seed / seed_label from tournament stage entries.
 */

/**
 * Numeric seed used for higher-seed-on-top ordering.
 */
export function numericSeedValue(entry, preferEntrySeed) {
  if (preferEntrySeed) {
    return entry?.seed ?? entry?.elo_rank
  }
  return entry?.elo_rank ?? entry?.seed
}

/**
 * Seed map for BracketView geometry. Labels stay on seedLabelByTeamId.
 */
export function seedByTeamIdFromEntries(entries, preferEntrySeed) {
  return Object.fromEntries(
    (entries || [])
      .filter((entry) => entry.team?.id != null && numericSeedValue(entry, preferEntrySeed) != null)
      .map((entry) => [entry.team.id, numericSeedValue(entry, preferEntrySeed)]),
  )
}

/**
 * Pool-finish labels keyed by team id when the API sent A1/B3 style text.
 */
export function seedLabelByTeamIdFromEntries(entries) {
  return Object.fromEntries(
    (entries || [])
      .filter((entry) => entry.team?.id != null && entry.seed_label)
      .map((entry) => [entry.team.id, entry.seed_label]),
  )
}

/**
 * Badge text: A1 for pool labels, #12 for numeric seeds.
 */
export function formatSeedBadge(seed, seedLabel) {
  if (seedLabel) {
    return String(seedLabel)
  }
  if (seed == null || seed === '') {
    return null
  }
  const text = String(seed)
  if (/[A-Za-z]/.test(text)) {
    return text
  }
  return `#${text}`
}
