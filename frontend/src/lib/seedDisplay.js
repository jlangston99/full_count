/*
 * FILE GUIDE — seedDisplay.js
 * What this is: Bracket/entrant seed badge helpers, plus the visible seeding-type caption.
 * What the user sees: Numeric #seeds on true-rank brackets; A1/B3 labels on pool-seeded cups;
 *   avoid_pool / same_pool / pool_partners (or the actual seeding source) on the bracket itself.
 * API endpoints: Reads seed / seed_label / stage.config.seeding from tournament stage payloads.
 */

const POOL_SEED_INITIALS = new Set(['last_round', 'interweave', 'pool_rank'])
const POOL_PLACEMENT_CAPTIONS = {
  SAME_POOL: 'same_pool',
  POOL_PARTNER: 'pool_partners',
  POOL_AVOID: 'avoid_pool',
}

/**
 * Resolve the stored initial seeding mode, including legacy top-level flags.
 * Returns null when the stage never recorded a seeding source.
 */
export function resolvedBracketSeedingInitial(config = {}) {
  const source = config && typeof config === 'object' ? config : {}
  const seeding = source.seeding && typeof source.seeding === 'object' ? source.seeding : {}
  const explicit = String(seeding.initial || '').trim()
  if (explicit) {
    return explicit
  }
  if (source.entry_by_finish) {
    return 'split_bracket'
  }
  if (source.cross_pool_seeding === 'interweave') {
    return 'interweave'
  }
  if (source.random_first_round) {
    return 'random'
  }
  return null
}

/**
 * True when seeds came from pool finishes (A1/B3 family), including last_round and play-in.
 */
export function isPoolSeededBracket(config = {}) {
  const source = config && typeof config === 'object' ? config : {}
  if (source.pairing === 'cross_group_play_in') {
    return true
  }
  const initial = resolvedBracketSeedingInitial(source)
  return Boolean(initial && POOL_SEED_INITIALS.has(initial))
}

/**
 * Visible bracket caption: pool placement names for pool-seeded cups,
 * otherwise the actual seeding source (club_power, league_standing, …).
 */
export function bracketSeedingCaption(config) {
  if (!config || typeof config !== 'object') {
    return null
  }
  const initial = resolvedBracketSeedingInitial(config)
  if (isPoolSeededBracket(config)) {
    if (initial === 'last_round') {
      return 'last_round'
    }
    const rawPlacement = String(config.seeding?.pool_placement || '').toUpperCase()
    if (POOL_PLACEMENT_CAPTIONS[rawPlacement]) {
      return POOL_PLACEMENT_CAPTIONS[rawPlacement]
    }
    return 'pool_partners'
  }
  return initial || null
}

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
