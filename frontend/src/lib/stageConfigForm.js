/*
 * FILE GUIDE — stageConfigForm.js
 * What this is: Structured stage config field state ↔ TournamentStage.config JSON.
 * What the user sees: Typed Create/Edit Tournament stage fields (no raw JSON).
 * API endpoints: Shapes config objects posted via /api/tournaments
 */

const BRACKET_FORMATS = new Set(['single_elim', 'double_elim', 'triple_elim'])
const INDEPENDENT_BRACKET_KEYS = ['independent_bracket_count', 'teams_per_bracket']
const DOUBLE_ELIM_ONLY_KEYS = ['no_grand_finals', 'advance_wb_and_lb']
const BRACKET_AUTHORING_KEYS = [
  'team_count',
  'seeded',
  'default_games',
  'rounds',
  'matchups_by_round',
  'seeding',
  'opening_seed_allocation',
  'play_in_byes',
  'winners_seeds',
  'middle_seeds',
  'entry_by_finish',
  'pairing',
  'home_advantage',
  'avoid_divisional_matchups',
  'encourage_divisional_matchups',
  'series_home_pattern',
  'grand_final_games',
  'advance_after_round',
]
const AUTHORING_KEYS_BY_FORMAT = {
  pool_play: new Set(['games_per_pair', 'keep_groups', 'tiebreakers']),
  swiss: new Set(['rounds', 'keep_groups', 'tiebreakers']),
  swiss_pool_race: new Set(['wins_to_advance', 'losses_to_eliminate', 'keep_groups', 'tiebreakers']),
  single_elim: new Set([...BRACKET_AUTHORING_KEYS, ...INDEPENDENT_BRACKET_KEYS]),
  double_elim: new Set([
    ...BRACKET_AUTHORING_KEYS,
    ...INDEPENDENT_BRACKET_KEYS,
    ...DOUBLE_ELIM_ONLY_KEYS,
  ]),
  triple_elim: new Set([...BRACKET_AUTHORING_KEYS, ...INDEPENDENT_BRACKET_KEYS]),
  best_of_series: new Set(['matchups']),
}

const SEEDING_INITIAL_OPTIONS = [
  'national_ranking',
  'club_power',
  'league_standing',
  'random',
  'pool_rank',
  'split_bracket',
  'preserve_entry_seeds',
]
const POOL_PLACEMENT_OPTIONS = ['SAME_POOL', 'POOL_PARTNER', 'POOL_AVOID']
const RESEED_METRIC_OPTIONS = [
  'entry_seed',
  'national_ranking',
  'club_power',
  'league_standing',
  'pool_finish',
  'random',
]
const OPENING_SEED_OPTIONS = ['striped', 'contiguous', 'world_cup_pots']
const PAIRING_OPTIONS = ['cross_group_play_in']
const HOME_ADVANTAGE_OPTIONS = ['higher_seed', 'division_winner', 'better_record_after_round1']
const ENTRY_PATH_OPTIONS = ['winners', 'losers']
const TRIPLE_ELIM_ENTRY_PATH_OPTIONS = ['winners', 'middle', 'losers']

/** SIM-452: common best-of / series lengths (odd counts + single game). */
export const BEST_OF_GAME_OPTIONS = ['1', '3', '5', '7', '9']
/** Pool home-and-home vs once. */
export const GAMES_PER_PAIR_OPTIONS = ['1', '2', '3', '4']
/** Independent mini-bracket sizes (powers of two). */
export const TEAMS_PER_BRACKET_OPTIONS = ['2', '4', '8', '16', '32']
/** Preset H/A series patterns; blank = engine default; __custom__ unlocks free text. */
export const SERIES_HOME_PATTERN_PRESETS = [
  { value: '', label: 'Engine default' },
  { value: 'H', label: 'H (1 game home)' },
  { value: 'HAH', label: 'HAH (first to 2 wins)' },
  { value: 'HHAHH', label: 'HHAHH (first to 3 wins)' },
  { value: 'HHAAHAH', label: 'HHAAHAH (first to 4 wins)' },
  { value: 'HHHAAAAHH', label: 'HHHAAAAHH (first to 5 wins)' },
  { value: '__custom__', label: 'Custom pattern…' },
]

/**
 * Entry-by-finish path choices for a bracket format.
 * Triple elim exposes middle (L1); double/single stay winners/losers only.
 */
function entryPathOptionsForFormat(format) {
  if (format === 'triple_elim') {
    return TRIPLE_ELIM_ENTRY_PATH_OPTIONS
  }
  return ENTRY_PATH_OPTIONS
}

/**
 * Normalize a stored entry path for the given format.
 */
function normalizeEntryPath(path, format) {
  const cleaned = cleanText(path)
  if (!cleaned) {
    return undefined
  }
  if (cleaned === 'losers') {
    return 'losers'
  }
  if (cleaned === 'middle') {
    // Middle maps to L1 and is only authored for triple elim.
    return format === 'triple_elim' ? 'middle' : 'losers'
  }
  return 'winners'
}

const TIEBREAKER_CRITERION_IDS = new Set([
  'h2h',
  'run_diff',
  'runs_scored',
  'runs_allowed',
  'mini_table',
  'game',
  'runs_per_out',
  'runs_allowed_per_ip',
  'runs_scored_per_ab',
  'draw',
])

const TIEBREAKER_CRITERION_ALIASES = {
  seed: 'draw',
}

/**
 * Normalize authored tiebreaker list; null means omit key (Default ladder).
 * Legacy ``seed`` maps to ``draw``.
 */
function normalizeTiebreakers(value) {
  if (value == null) {
    return null
  }
  if (!Array.isArray(value)) {
    return null
  }
  const seen = new Set()
  const ordered = []
  for (const item of value) {
    if (typeof item !== 'string') {
      continue
    }
    const id = TIEBREAKER_CRITERION_ALIASES[item] || item
    if (!TIEBREAKER_CRITERION_IDS.has(id) || seen.has(id)) {
      continue
    }
    ordered.push(id)
    seen.add(id)
  }
  return ordered.length ? ordered : null
}

/**
 * True when n is a power of two >= 2.
 */
function isPowerOfTwoAtLeastTwo(value) {
  return typeof value === 'number' && value >= 2 && (value & (value - 1)) === 0
}

/**
 * Trim string or return undefined if empty.
 */
function cleanText(value) {
  const trimmed = value?.trim()
  return trimmed ? trimmed : undefined
}

/**
 * Parse integer from form input, undefined if blank, null if invalid.
 */
function optionalInteger(value) {
  if (value === '' || value === null || value === undefined) {
    return undefined
  }
  const parsed = Number.parseInt(String(value), 10)
  return Number.isFinite(parsed) ? parsed : null
}

/**
 * Default nested seeding fields for bracket authoring.
 */
function defaultSeedingFields() {
  return {
    seeding_initial: 'pool_rank',
    seeding_pool_placement: 'POOL_PARTNER',
    seeding_reseed_each_round: false,
    seeding_reseed_metric: 'entry_seed',
    seeding_shuffle_within_band: true,
    seeding_order_band_by_stage_record: false,
  }
}

/**
 * Optional bracket authoring fields shared across elim formats.
 */
function defaultExtendedBracketFields(format) {
  const fields = {
    ...defaultSeedingFields(),
    opening_seed_allocation: '',
    play_in_byes: '',
    winners_seeds: '',
    middle_seeds: '',
    entry_by_finish_rows: [],
    pairing: '',
    home_advantage: '',
    divisional_matchups: 'off',
    series_home_pattern: '',
    advance_after_round: '',
  }
  if (format === 'double_elim') {
    fields.grand_final_games = ''
  }
  return fields
}

/**
 * Hydrate entry_by_finish object into editable rows.
 */
function entryByFinishRowsFromConfig(entryByFinish, format) {
  if (!entryByFinish || typeof entryByFinish !== 'object' || Array.isArray(entryByFinish)) {
    return []
  }
  return Object.entries(entryByFinish)
    .map(([rank, path]) => ({
      rank: String(rank),
      path: normalizeEntryPath(path, format) || 'winners',
    }))
    .sort((left, right) => (Number(left.rank) || 0) - (Number(right.rank) || 0))
}

/**
 * Build entry_by_finish object from form rows.
 */
function entryByFinishFromRows(rows = [], format) {
  const payload = {}
  for (const row of rows) {
    const rank = optionalInteger(row.rank)
    const path = normalizeEntryPath(row.path, format)
    if (rank == null || rank < 1 || !path) {
      continue
    }
    payload[String(rank)] = path
  }
  return Object.keys(payload).length ? payload : undefined
}

/**
 * Infer / hydrate seeding form fields from stage config (legacy fallbacks included).
 */
function seedingFieldsFromConfig(source = {}) {
  const seeding = source.seeding && typeof source.seeding === 'object' ? source.seeding : {}
  let initial = cleanText(seeding.initial)
  if (!initial) {
    if (source.entry_by_finish) {
      initial = 'split_bracket'
    } else if (source.cross_pool_seeding === 'interweave') {
      initial = 'interweave'
    } else if (source.random_first_round) {
      initial = 'random'
    } else {
      initial = 'last_round'
    }
  }
  if (initial === 'interweave') {
    initial = 'pool_rank'
  }
  const poolPlacement = String(seeding.pool_placement || 'POOL_PARTNER').toUpperCase()
  return {
    seeding_initial: initial,
    seeding_pool_placement: POOL_PLACEMENT_OPTIONS.includes(poolPlacement) ? poolPlacement : 'POOL_PARTNER',
    seeding_reseed_each_round: seeding.reseed_each_round !== false,
    seeding_reseed_metric: cleanText(seeding.reseed_metric) || 'entry_seed',
    seeding_shuffle_within_band: seeding.shuffle_within_band !== false,
    seeding_order_band_by_stage_record: Boolean(seeding.order_band_by_stage_record),
  }
}

/**
 * Write nested config.seeding from structured fields.
 */
function buildSeedingPayload(fields = {}) {
  const initial = cleanText(fields.seeding_initial) || 'pool_rank'
  const payload = {
    initial,
    shuffle_within_band: fields.seeding_shuffle_within_band !== false,
    reseed_each_round: fields.seeding_reseed_each_round !== false,
    reseed_metric: cleanText(fields.seeding_reseed_metric) || 'entry_seed',
  }
  if (initial === 'pool_rank' || initial === 'interweave') {
    const placement = String(fields.seeding_pool_placement || 'POOL_PARTNER').toUpperCase()
    payload.pool_placement = POOL_PLACEMENT_OPTIONS.includes(placement) ? placement : 'POOL_PARTNER'
  }
  if (fields.seeding_order_band_by_stage_record) {
    payload.order_band_by_stage_record = true
  }
  return payload
}

/**
 * Apply optional extended bracket keys onto a payload (omit blanks).
 */
function applyExtendedBracketFields(payload, fields = {}, format) {
  payload.seeding = buildSeedingPayload(fields)

  const opening = cleanText(fields.opening_seed_allocation)
  if (opening) {
    payload.opening_seed_allocation = opening
  } else {
    delete payload.opening_seed_allocation
  }

  const playInByes = optionalInteger(fields.play_in_byes)
  if (playInByes != null && playInByes > 0) {
    payload.play_in_byes = playInByes
  } else {
    delete payload.play_in_byes
  }

  const entryByFinish = entryByFinishFromRows(fields.entry_by_finish_rows, format)
  let winnersSeeds = optionalInteger(fields.winners_seeds)
  // SIM-367: when authors map finish ranks to losers/middle but leave winners_seeds
  // blank, infer a single-pool band size so runtime can seat the losers side.
  if (
    (winnersSeeds == null || winnersSeeds <= 0) &&
    entryByFinish &&
    Object.values(entryByFinish).some((path) => path === 'losers' || path === 'middle')
  ) {
    const teamCount = optionalInteger(fields.team_count)
    const nonWinnerRanks = Object.values(entryByFinish).filter(
      (path) => path === 'losers' || path === 'middle',
    ).length
    const winnerRanks = Object.values(entryByFinish).filter((path) => path === 'winners').length
    const mappedRanks = winnerRanks + nonWinnerRanks
    if (teamCount != null && mappedRanks > 0 && teamCount % mappedRanks === 0 && winnerRanks > 0) {
      winnersSeeds = winnerRanks * (teamCount / mappedRanks)
    } else if (teamCount != null && nonWinnerRanks > 0 && teamCount > nonWinnerRanks) {
      winnersSeeds = teamCount - nonWinnerRanks
    }
  }
  if (winnersSeeds != null && winnersSeeds > 0) {
    payload.winners_seeds = winnersSeeds
  } else {
    delete payload.winners_seeds
  }

  const middleSeeds = optionalInteger(fields.middle_seeds)
  if (format === 'triple_elim' && middleSeeds != null && middleSeeds > 0) {
    payload.middle_seeds = middleSeeds
  } else {
    delete payload.middle_seeds
  }

  if (entryByFinish) {
    payload.entry_by_finish = entryByFinish
  } else {
    delete payload.entry_by_finish
  }

  const pairing = cleanText(fields.pairing)
  if (pairing) {
    payload.pairing = pairing
  } else {
    delete payload.pairing
  }

  const homeAdvantage = cleanText(fields.home_advantage)
  if (homeAdvantage) {
    payload.home_advantage = homeAdvantage
  } else {
    delete payload.home_advantage
  }

  if (fields.divisional_matchups === 'avoid') {
    payload.avoid_divisional_matchups = true
    delete payload.encourage_divisional_matchups
  } else if (fields.divisional_matchups === 'encourage') {
    payload.encourage_divisional_matchups = true
    delete payload.avoid_divisional_matchups
  } else {
    delete payload.avoid_divisional_matchups
    delete payload.encourage_divisional_matchups
  }

  const seriesHomePattern = cleanText(fields.series_home_pattern)?.toUpperCase()
  if (seriesHomePattern) {
    payload.series_home_pattern = seriesHomePattern
  } else {
    delete payload.series_home_pattern
  }

  const advanceAfterRound = optionalInteger(fields.advance_after_round)
  if (advanceAfterRound != null && advanceAfterRound > 0) {
    payload.advance_after_round = advanceAfterRound
  } else {
    delete payload.advance_after_round
  }

  if (format === 'double_elim') {
    const grandFinalGames = optionalInteger(fields.grand_final_games)
    if (grandFinalGames != null) {
      payload.grand_final_games = grandFinalGames
    } else {
      delete payload.grand_final_games
    }
  } else {
    delete payload.grand_final_games
  }
}

/**
 * Hydrate optional extended bracket fields from config.
 */
function extendedBracketFieldsFromConfig(format, source = {}) {
  const fields = {
    ...seedingFieldsFromConfig(source),
    opening_seed_allocation: cleanText(source.opening_seed_allocation) || '',
    play_in_byes: source.play_in_byes != null && Number(source.play_in_byes) > 0 ? String(source.play_in_byes) : '',
    winners_seeds:
      source.winners_seeds != null && Number(source.winners_seeds) > 0 ? String(source.winners_seeds) : '',
    middle_seeds:
      format === 'triple_elim' && source.middle_seeds != null && Number(source.middle_seeds) > 0
        ? String(source.middle_seeds)
        : '',
    entry_by_finish_rows: entryByFinishRowsFromConfig(source.entry_by_finish, format),
    pairing: cleanText(source.pairing) || '',
    home_advantage: cleanText(source.home_advantage) || '',
    divisional_matchups: source.avoid_divisional_matchups
      ? 'avoid'
      : source.encourage_divisional_matchups
        ? 'encourage'
        : 'off',
    series_home_pattern: cleanText(source.series_home_pattern) || '',
    advance_after_round:
      source.advance_after_round != null && Number(source.advance_after_round) > 0
        ? String(source.advance_after_round)
        : '',
  }
  if (format === 'double_elim') {
    fields.grand_final_games =
      source.grand_final_games != null ? String(source.grand_final_games) : ''
  }
  return fields
}

/**
 * Default structured fields for a stage format.
 */
export function defaultConfigFields(format) {
  if (format === 'pool_play') {
    return { games_per_pair: '1', keep_groups: false, tiebreakers: null }
  }
  if (format === 'swiss') {
    return { swiss_rounds: '5', keep_groups: false, tiebreakers: null }
  }
  if (format === 'swiss_pool_race') {
    return {
      wins_to_advance: '4',
      losses_to_eliminate: '4',
      keep_groups: false,
      tiebreakers: null,
    }
  }
  if (BRACKET_FORMATS.has(format)) {
    const fields = {
      team_count: '8',
      seeded: true,
      default_games: '7',
      round_best_of: [],
      independent_bracket_count: '',
      teams_per_bracket: '',
      ...defaultExtendedBracketFields(format),
    }
    if (format === 'double_elim') {
      fields.no_grand_finals = false
    }
    return fields
  }
  if (format === 'best_of_series') {
    return { series_games: '7' }
  }
  return {}
}

/**
 * Hydrate structured fields from an existing stage config object.
 */
export function configFieldsFromConfig(format, config = {}) {
  const source = config && typeof config === 'object' ? config : {}
  if (format === 'pool_play') {
    return {
      games_per_pair:
        source.games_per_pair != null ? String(source.games_per_pair) : '1',
      keep_groups: Boolean(source.keep_groups),
      tiebreakers: normalizeTiebreakers(source.tiebreakers),
    }
  }
  if (format === 'swiss') {
    return {
      swiss_rounds: source.rounds != null ? String(source.rounds) : '5',
      keep_groups: Boolean(source.keep_groups),
      tiebreakers: normalizeTiebreakers(source.tiebreakers),
    }
  }
  if (format === 'swiss_pool_race') {
    return {
      wins_to_advance:
        source.wins_to_advance != null ? String(source.wins_to_advance) : '4',
      losses_to_eliminate:
        source.losses_to_eliminate != null ? String(source.losses_to_eliminate) : '4',
      keep_groups: Boolean(source.keep_groups),
      tiebreakers: normalizeTiebreakers(source.tiebreakers),
    }
  }
  if (BRACKET_FORMATS.has(format)) {
    const roundBestOf = []
    if (Array.isArray(source.rounds)) {
      for (const row of source.rounds) {
        roundBestOf.push({
          round: row?.round != null ? String(row.round) : '',
          games: row?.games != null ? String(row.games) : '',
        })
      }
    } else if (source.matchups_by_round && typeof source.matchups_by_round === 'object') {
      for (const [round, games] of Object.entries(source.matchups_by_round)) {
        roundBestOf.push({ round: String(round), games: String(games) })
      }
      roundBestOf.sort((left, right) => (Number(left.round) || 0) - (Number(right.round) || 0))
    }
    // League playoffs often store BoN only on rounds[] — hydrate Default games from that.
    let defaultGames = source.default_games != null ? String(source.default_games) : ''
    if (!defaultGames) {
      const fromRounds = roundBestOf.find((row) => cleanText(row.games))
      defaultGames = fromRounds?.games || '7'
    }
    const fields = {
      team_count: source.team_count != null ? String(source.team_count) : '',
      seeded: source.seeded !== false,
      default_games: defaultGames,
      round_best_of: roundBestOf,
      independent_bracket_count:
        source.independent_bracket_count != null && Number(source.independent_bracket_count) > 1
          ? String(source.independent_bracket_count)
          : '',
      teams_per_bracket:
        source.teams_per_bracket != null ? String(source.teams_per_bracket) : '',
      ...extendedBracketFieldsFromConfig(format, source),
    }
    if (format === 'double_elim') {
      fields.no_grand_finals = Boolean(source.no_grand_finals || source.advance_wb_and_lb)
    }
    return fields
  }
  if (format === 'best_of_series') {
    const first = Array.isArray(source.matchups) ? source.matchups[0] : null
    return {
      series_games: first?.games != null ? String(first.games) : '7',
    }
  }
  return defaultConfigFields(format)
}

/**
 * Preserve runtime / unknown keys so edit does not wipe sim state.
 */
export function extractConfigExtra(format, config = {}) {
  const source = config && typeof config === 'object' ? config : {}
  const managed = AUTHORING_KEYS_BY_FORMAT[format] || new Set()
  const extra = {}
  for (const [key, value] of Object.entries(source)) {
    if (!managed.has(key)) {
      extra[key] = value
    }
  }
  return extra
}

/**
 * Group names for pool/swiss config sync.
 */
function groupNamePayload(groups = [], previousGroups = []) {
  const teamIdsByName = new Map()
  for (const group of previousGroups) {
    const name = cleanText(group?.name)
    if (name && Array.isArray(group.team_ids) && group.team_ids.length) {
      teamIdsByName.set(name, group.team_ids)
    }
  }
  return groups
    .map((group) => cleanText(group.name))
    .filter(Boolean)
    .map((name) => {
      const teamIds = teamIdsByName.get(name)
      return teamIds ? { name, team_ids: teamIds } : { name }
    })
}

/**
 * Build TournamentStage.config from structured fields + UI groups.
 */
export function buildStageConfig(format, fields = {}, groups = [], extra = {}) {
  const payload = { ...extra }

  if (format === 'pool_play') {
    const gamesPerPair = optionalInteger(fields.games_per_pair) ?? 1
    payload.games_per_pair = gamesPerPair
    payload.groups = groupNamePayload(groups, extra.groups)
    if (fields.keep_groups) {
      payload.keep_groups = true
    } else {
      delete payload.keep_groups
    }
    const tiebreakers = normalizeTiebreakers(fields.tiebreakers)
    if (tiebreakers) {
      payload.tiebreakers = tiebreakers
    } else {
      delete payload.tiebreakers
    }
    return payload
  }

  if (format === 'swiss') {
    payload.rounds = optionalInteger(fields.swiss_rounds) ?? 5
    payload.groups = groupNamePayload(groups, extra.groups)
    if (fields.keep_groups) {
      payload.keep_groups = true
    } else {
      delete payload.keep_groups
    }
    const tiebreakers = normalizeTiebreakers(fields.tiebreakers)
    if (tiebreakers) {
      payload.tiebreakers = tiebreakers
    } else {
      delete payload.tiebreakers
    }
    return payload
  }

  if (format === 'swiss_pool_race') {
    payload.wins_to_advance = optionalInteger(fields.wins_to_advance) ?? 4
    payload.losses_to_eliminate = optionalInteger(fields.losses_to_eliminate) ?? 4
    // Plain: never keep leftover fixed-Swiss `rounds` — that poisoned end_stage estimates to 1.
    delete payload.rounds
    payload.groups = groupNamePayload(groups, extra.groups)
    if (fields.keep_groups) {
      payload.keep_groups = true
    } else {
      delete payload.keep_groups
    }
    const tiebreakers = normalizeTiebreakers(fields.tiebreakers)
    if (tiebreakers) {
      payload.tiebreakers = tiebreakers
    } else {
      delete payload.tiebreakers
    }
    return payload
  }

  if (BRACKET_FORMATS.has(format)) {
    const teamCount = optionalInteger(fields.team_count)
    if (teamCount != null) {
      payload.team_count = teamCount
    } else {
      delete payload.team_count
    }
    payload.seeded = Boolean(fields.seeded)
    const defaultGames = optionalInteger(fields.default_games)
    if (defaultGames != null) {
      payload.default_games = defaultGames
    } else {
      delete payload.default_games
    }

    const rounds = (fields.round_best_of || [])
      .map((row) => ({
        round: optionalInteger(row.round),
        games: optionalInteger(row.games),
      }))
      .filter((row) => row.round != null && row.games != null)

    delete payload.matchups_by_round
    if (rounds.length) {
      payload.rounds = rounds
    } else {
      delete payload.rounds
    }

    const independentCount = optionalInteger(fields.independent_bracket_count)
    if (independentCount != null && independentCount > 1) {
      payload.independent_bracket_count = independentCount
      const teamsPerBracket = optionalInteger(fields.teams_per_bracket)
      if (teamsPerBracket != null) {
        payload.teams_per_bracket = teamsPerBracket
      } else {
        delete payload.teams_per_bracket
      }
    } else {
      delete payload.independent_bracket_count
      delete payload.teams_per_bracket
    }

    if (format === 'double_elim') {
      if (fields.no_grand_finals) {
        payload.no_grand_finals = true
        payload.advance_wb_and_lb = true
      } else {
        delete payload.no_grand_finals
        delete payload.advance_wb_and_lb
      }
    } else {
      delete payload.no_grand_finals
      delete payload.advance_wb_and_lb
    }

    applyExtendedBracketFields(payload, fields, format)
    return payload
  }

  if (format === 'best_of_series') {
    const games = optionalInteger(fields.series_games) ?? 7
    payload.matchups = [{ games }]
    return payload
  }

  return payload
}

/**
 * True when games count is a valid single game or odd best-of length.
 */
function isValidSeriesLength(games) {
  return typeof games === 'number' && games >= 1 && (games === 1 || games % 2 === 1)
}

/**
 * Validate extended bracket authoring fields.
 */
function validateExtendedBracketFields(format, fields = {}) {
  const initial = cleanText(fields.seeding_initial)
  if (initial && !SEEDING_INITIAL_OPTIONS.includes(initial) && !['last_round', 'interweave'].includes(initial)) {
    return 'Seeding initial mode is not recognized.'
  }
  const poolPlacement = cleanText(fields.seeding_pool_placement)?.toUpperCase()
  if (
    (initial === 'pool_rank' || initial === 'interweave') &&
    poolPlacement &&
    !POOL_PLACEMENT_OPTIONS.includes(poolPlacement)
  ) {
    return 'Pool placement must be SAME_POOL, POOL_PARTNER, or POOL_AVOID.'
  }
  const reseedMetric = cleanText(fields.seeding_reseed_metric)
  if (reseedMetric && !RESEED_METRIC_OPTIONS.includes(reseedMetric)) {
    return 'Re-seed metric is not recognized.'
  }
  const opening = cleanText(fields.opening_seed_allocation)
  if (opening && !OPENING_SEED_OPTIONS.includes(opening)) {
    return 'Opening seed allocation must be striped, contiguous, or world_cup_pots.'
  }
  const pairing = cleanText(fields.pairing)
  if (pairing && !PAIRING_OPTIONS.includes(pairing)) {
    return 'Pairing must be blank or cross_group_play_in.'
  }
  const homeAdvantage = cleanText(fields.home_advantage)
  if (homeAdvantage && !HOME_ADVANTAGE_OPTIONS.includes(homeAdvantage)) {
    return 'Home advantage policy is not recognized.'
  }

  const playInByes = optionalInteger(fields.play_in_byes)
  if (fields.play_in_byes !== '' && fields.play_in_byes != null && playInByes == null) {
    return 'Play-in byes must be a whole number.'
  }
  if (playInByes != null && playInByes < 0) {
    return 'Play-in byes cannot be negative.'
  }

  const winnersSeeds = optionalInteger(fields.winners_seeds)
  if (fields.winners_seeds !== '' && fields.winners_seeds != null && winnersSeeds == null) {
    return 'Winners seeds must be a whole number.'
  }
  if (winnersSeeds != null && winnersSeeds < 1) {
    return 'Winners seeds must be at least 1.'
  }

  const middleSeeds = optionalInteger(fields.middle_seeds)
  if (fields.middle_seeds !== '' && fields.middle_seeds != null && middleSeeds == null) {
    return 'Middle seeds must be a whole number.'
  }
  if (middleSeeds != null && middleSeeds < 1) {
    return 'Middle seeds must be at least 1.'
  }
  if (format !== 'triple_elim' && middleSeeds != null) {
    return 'Middle seeds are only valid for triple elimination.'
  }

  const advanceAfterRound = optionalInteger(fields.advance_after_round)
  if (
    fields.advance_after_round !== '' &&
    fields.advance_after_round != null &&
    advanceAfterRound == null
  ) {
    return 'Advance after round must be a whole number.'
  }
  if (advanceAfterRound != null && advanceAfterRound < 1) {
    return 'Advance after round must be at least 1.'
  }

  const seriesHomePattern = cleanText(fields.series_home_pattern)?.toUpperCase()
  if (seriesHomePattern && /[^HA]/.test(seriesHomePattern)) {
    return 'Series home pattern may only contain H and A.'
  }

  const entryPaths = entryPathOptionsForFormat(format)
  for (const row of fields.entry_by_finish_rows || []) {
    if (!cleanText(row.rank) && !cleanText(row.path)) {
      continue
    }
    const rank = optionalInteger(row.rank)
    const path = cleanText(row.path)
    if (rank == null || rank < 1) {
      return 'Each entry-by-finish row needs a positive pool finish rank.'
    }
    if (!path || !entryPaths.includes(path)) {
      return format === 'triple_elim'
        ? 'Each entry-by-finish row needs path winners, middle, or losers.'
        : 'Each entry-by-finish row needs path winners or losers.'
    }
  }

  if (format === 'double_elim') {
    const grandFinalGames = optionalInteger(fields.grand_final_games)
    if (
      fields.grand_final_games !== '' &&
      fields.grand_final_games != null &&
      grandFinalGames == null
    ) {
      return 'Grand final games must be a whole number.'
    }
    if (grandFinalGames != null && !isValidSeriesLength(grandFinalGames)) {
      return 'Grand final games must be 1 or an odd best-of length (3, 5, 7, …).'
    }
  }

  return null
}

/**
 * Validate structured fields before save.
 */
export function validateStageConfigFields(format, fields = {}, groups = []) {
  if (format === 'pool_play') {
    const gamesPerPair = optionalInteger(fields.games_per_pair)
    if (gamesPerPair == null || gamesPerPair < 1) {
      return 'Pool play needs games per pair of at least 1.'
    }
    if (!groups.some((group) => cleanText(group.name))) {
      return 'Pool play needs at least one named group.'
    }
    return null
  }

  if (format === 'swiss') {
    const rounds = optionalInteger(fields.swiss_rounds)
    if (rounds == null || rounds < 1) {
      return 'Swiss stages need at least 1 round.'
    }
    if (!groups.some((group) => cleanText(group.name))) {
      return 'Swiss stages need at least one named group.'
    }
    return null
  }

  if (format === 'swiss_pool_race') {
    const winsToAdvance = optionalInteger(fields.wins_to_advance)
    if (winsToAdvance == null || winsToAdvance < 1) {
      return 'Swiss Pool Race needs wins to advance of at least 1.'
    }
    const lossesToEliminate = optionalInteger(fields.losses_to_eliminate)
    if (lossesToEliminate == null || lossesToEliminate < 1) {
      return 'Swiss Pool Race needs losses to eliminate of at least 1.'
    }
    if (!groups.some((group) => cleanText(group.name))) {
      return 'Swiss Pool Race stages need at least one named group.'
    }
    return null
  }

  if (BRACKET_FORMATS.has(format)) {
    const teamCount = optionalInteger(fields.team_count)
    if (fields.team_count !== '' && fields.team_count != null && teamCount == null) {
      return 'Team count must be a whole number.'
    }
    if (teamCount != null && teamCount < 2) {
      return 'Bracket team count must be at least 2.'
    }
    const defaultGames = optionalInteger(fields.default_games)
    if (fields.default_games !== '' && fields.default_games != null && defaultGames == null) {
      return 'Default games must be a whole number.'
    }
    if (defaultGames != null && !isValidSeriesLength(defaultGames)) {
      return 'Default games must be 1 or an odd best-of length (3, 5, 7, …).'
    }
    for (const row of fields.round_best_of || []) {
      if (!cleanText(row.round) && !cleanText(row.games)) {
        continue
      }
      const round = optionalInteger(row.round)
      const games = optionalInteger(row.games)
      if (round == null || round < 1) {
        return 'Each best-of row needs a positive round number (1 = opening round).'
      }
      if (games == null || !isValidSeriesLength(games)) {
        return 'Each best-of row needs games = 1 or an odd best-of length.'
      }
    }
    const independentCount = optionalInteger(fields.independent_bracket_count)
    if (
      fields.independent_bracket_count !== '' &&
      fields.independent_bracket_count != null &&
      independentCount == null
    ) {
      return 'Independent bracket count must be a whole number.'
    }
    if (independentCount != null && independentCount < 1) {
      return 'Independent bracket count must be at least 1.'
    }
    const teamsPerBracket = optionalInteger(fields.teams_per_bracket)
    if (
      fields.teams_per_bracket !== '' &&
      fields.teams_per_bracket != null &&
      teamsPerBracket == null
    ) {
      return 'Teams per bracket must be a whole number.'
    }
    if (independentCount != null && independentCount > 1) {
      if (teamsPerBracket == null || !isPowerOfTwoAtLeastTwo(teamsPerBracket)) {
        return 'Teams per bracket must be a power of two (2, 4, 8, …) when using independent brackets.'
      }
      if (teamCount != null && teamCount !== independentCount * teamsPerBracket) {
        return `Team count should equal independent brackets × teams per bracket (${independentCount * teamsPerBracket}).`
      }
    } else if (teamsPerBracket != null && !isPowerOfTwoAtLeastTwo(teamsPerBracket)) {
      return 'Teams per bracket must be a power of two (2, 4, 8, …).'
    }
    return validateExtendedBracketFields(format, fields)
  }

  if (format === 'best_of_series') {
    const games = optionalInteger(fields.series_games)
    if (games == null || !isValidSeriesLength(games)) {
      return 'Best-of series needs games = 1 or an odd best-of length (3, 5, 7, …).'
    }
    return null
  }

  return null
}

/**
 * Resolve a stage's config object whether it uses fields or legacy config_text.
 */
export function resolveStageConfig(stage) {
  if (stage?.config_fields) {
    return buildStageConfig(stage.format, stage.config_fields, stage.groups || [], stage.config_extra || {})
  }
  if (stage?.config_text != null) {
    const trimmed = String(stage.config_text).trim()
    if (!trimmed) {
      return {}
    }
    return JSON.parse(trimmed)
  }
  return {}
}

/**
 * Short hint under the structured fields for the active format.
 */
export function configHintForFormat(format) {
  if (format === 'pool_play') {
    return 'Full round-robin in each named group. Games per poolmate multiplies every matchup; group redraw and tiebreakers live under Advanced.'
  }
  if (format === 'swiss') {
    return 'Fixed-round Swiss with same-record pairing inside each group. Prefer Swiss race for win/loss thresholds.'
  }
  if (format === 'swiss_pool_race') {
    return 'Same-record race: first to the win threshold advances, first to the loss threshold is out. Max games per team = wins + losses − 1 (7 at 4/4).'
  }
  if (format === 'double_elim') {
    return 'Primary strip: team count, series length, re-pair vs locked paths. Advanced holds placement, home/series, and per-round best-of.'
  }
  if (format === 'single_elim' || format === 'triple_elim') {
    return 'Primary strip: team count, series length, re-pair vs locked paths. Advanced holds placement, home/series, and per-round best-of.'
  }
  if (BRACKET_FORMATS.has(format)) {
    return 'Primary strip: team count, series length, re-pair vs locked paths. Advanced holds the rest.'
  }
  if (format === 'best_of_series') {
    return 'Standalone best-of stage. Sim uses the series length from this field.'
  }
  return 'Configure this stage with the fields above.'
}

export {
  ENTRY_PATH_OPTIONS,
  TRIPLE_ELIM_ENTRY_PATH_OPTIONS,
  entryPathOptionsForFormat,
  HOME_ADVANTAGE_OPTIONS,
  OPENING_SEED_OPTIONS,
  PAIRING_OPTIONS,
  POOL_PLACEMENT_OPTIONS,
  RESEED_METRIC_OPTIONS,
  SEEDING_INITIAL_OPTIONS,
}
