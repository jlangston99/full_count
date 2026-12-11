/*
 * FILE GUIDE — homeHub.js
 * What this is: Home competition-hub ranking, live-track detection, catalog + filter helpers, last-choice persistence.
 * What the user sees: Which league/tournament cards appear on Home (full season tournament catalog), and which one is restored when idle.
 * API endpoints: None; reads season/tournament payloads already loaded by Home.
 */

export const HOME_HUB_STORAGE_KEY = 'ootp-home-hub-choice'

export const TOURNAMENT_PHASES = new Set([
  'intl_phase_i',
  'intl_phase_ii',
  'intl_phase_iii',
  'preseason_phase_i',
  'preseason_phase_ii',
  'preseason_phase_iii',
  'postseason_i',
  'postseason_ii',
  'gac',
  'playoffs',
])

/**
 * Map legacy phase aliases to the current calendar name.
 */
export function normalizePhase(phase) {
  if (phase === 'playoffs') {
    return 'postseason_i'
  }
  return phase || ''
}

/**
 * Load the commissioner's last focused hub card from localStorage.
 */
export function loadHomeHubChoice() {
  try {
    const raw = localStorage.getItem(HOME_HUB_STORAGE_KEY)
    if (!raw) {
      return null
    }
    const parsed = JSON.parse(raw)
    if (parsed?.kind !== 'league' && parsed?.kind !== 'tournament') {
      return null
    }
    const id = Number(parsed.id)
    if (!Number.isFinite(id)) {
      return null
    }
    return { kind: parsed.kind, id }
  } catch {
    return null
  }
}

/**
 * Persist the last focused hub card.
 */
export function saveHomeHubChoice(choice) {
  if (!choice?.kind || choice.id == null) {
    return
  }
  try {
    localStorage.setItem(HOME_HUB_STORAGE_KEY, JSON.stringify({ kind: choice.kind, id: choice.id }))
  } catch {
    // ignore quota / private-mode failures
  }
}

/**
 * In-progress cups for the live season only (SIM-43 lock).
 */
export function inProgressTournaments(tournaments = [], season) {
  return (tournaments || []).filter(
    (tournament) => tournament.status === 'in_progress' && (season == null || tournament.season === season),
  )
}

/**
 * Full competition-hub tournament catalog for a season (all statuses).
 * When season is null, returns every tournament — same breadth as league cards.
 */
export function seasonTournaments(tournaments = [], season) {
  if (season == null) {
    return [...(tournaments || [])]
  }
  const seasonNumber = Number(season)
  return (tournaments || []).filter((tournament) => Number(tournament.season) === seasonNumber)
}

/**
 * Filter hub cards by name / meta / status (case-insensitive substring).
 */
export function filterHubCards(cards = [], query = '') {
  const needle = String(query || '').trim().toLowerCase()
  if (!needle) {
    return cards
  }
  return cards.filter((card) => {
    const haystack = [card.name, card.meta, card.status, card.kind, card.phase]
      .filter((value) => value != null && value !== '')
      .join(' ')
      .toLowerCase()
    return haystack.includes(needle)
  })
}

/**
 * Decide which tracks are live and which card sets Home should render.
 *
 * Leagues and tournaments do not run at the same time. Empty tracks omit cards.
 * Idle (neither live) restores last choice; if last was tournaments, show the
 * full season catalog (not only in-progress cups). Fall back to leagues when
 * that catalog is empty.
 */
export function resolveHomeHub({ phase, season, tournaments = [], lastChoice = null } = {}) {
  const currentPhase = normalizePhase(phase)
  const leaguesLive = currentPhase === 'league'
  const liveCups = inProgressTournaments(tournaments, season)
  const catalogCups = seasonTournaments(tournaments, season)
  const phaseMatchedCup = liveCups.some((tournament) => normalizePhase(tournament.phase) === currentPhase)
  // Tournament-phase desks show the full season catalog (pending / live / complete),
  // not only cups already marked in_progress.
  const tournamentsLive = Boolean(
    catalogCups.length && (TOURNAMENT_PHASES.has(currentPhase) || phaseMatchedCup),
  )
  const idle = !leaguesLive && !tournamentsLive

  let showLeagues = false
  let showTournaments = false

  if (leaguesLive) {
    showLeagues = true
  }
  if (tournamentsLive) {
    showTournaments = true
  }

  if (idle) {
    if (lastChoice?.kind === 'tournament' && catalogCups.length) {
      showTournaments = true
    } else {
      showLeagues = true
    }
  }

  return {
    liveTrack: leaguesLive ? 'leagues' : tournamentsLive ? 'tournaments' : 'idle',
    showLeagues,
    showTournaments,
    liveCups,
    catalogCups,
  }
}

/**
 * Rank hub cards: in-progress / phase-live first, then last choice, prestige, name.
 */
export function rankHubCards(cards = [], { currentPhase, lastChoice } = {}) {
  const phase = normalizePhase(currentPhase)
  return [...cards].sort((left, right) => {
    const leftInProgress = left.kind === 'tournament' && left.status === 'in_progress' ? 1 : 0
    const rightInProgress = right.kind === 'tournament' && right.status === 'in_progress' ? 1 : 0
    if (leftInProgress !== rightInProgress) {
      return rightInProgress - leftInProgress
    }
    const leftLive = left.kind === 'tournament' && normalizePhase(left.phase) === phase ? 1 : 0
    const rightLive = right.kind === 'tournament' && normalizePhase(right.phase) === phase ? 1 : 0
    if (leftLive !== rightLive) {
      return rightLive - leftLive
    }
    const leftChosen = lastChoice && left.kind === lastChoice.kind && left.id === lastChoice.id ? 1 : 0
    const rightChosen = lastChoice && right.kind === lastChoice.kind && right.id === lastChoice.id ? 1 : 0
    if (leftChosen !== rightChosen) {
      return rightChosen - leftChosen
    }
    const prestigeDiff = (right.prestige || 0) - (left.prestige || 0)
    if (prestigeDiff !== 0) {
      return prestigeDiff
    }
    return String(left.name || '').localeCompare(String(right.name || ''))
  })
}

/**
 * Primary "now" card: last choice if still in the list, otherwise the top-ranked card.
 */
export function pickPrimaryCard(cards = [], lastChoice = null) {
  if (lastChoice) {
    const match = cards.find((card) => card.kind === lastChoice.kind && card.id === lastChoice.id)
    if (match) {
      return match
    }
  }
  return cards[0] || null
}

/** Pool / race formats that render standings tables instead of elimination brackets. */
export const POOL_STAGE_FORMATS = new Set(['pool_play', 'swiss', 'swiss_pool_race', 'round_robin'])

/** Above this many series, Home prefers a single-round view over the full chart. */
export const HOME_LARGE_BRACKET_SERIES = 32

/**
 * Last stage of a tournament detail payload (highest stage_number).
 */
export function pickFinalStage(tournament) {
  const stages = [...(tournament?.stages || [])].sort(
    (left, right) => (Number(left.stage_number) || 0) - (Number(right.stage_number) || 0),
  )
  return stages.at(-1) || null
}

/**
 * Whether a stage still needs attention on Home (not finished).
 * Missing/empty status counts as incomplete — Olympics and freshly opened
 * stages sometimes omit status on slim payloads.
 */
export function isStageIncomplete(stage) {
  if (!stage) {
    return false
  }
  const status = String(stage.status || '').trim().toLowerCase()
  return status !== 'complete'
}

/**
 * First incomplete stage, so Home tracks the live round instead of an empty final.
 * Prefer an explicitly in-progress stage when several are still open.
 */
export function pickActiveStage(tournament) {
  const stages = [...(tournament?.stages || [])].sort(
    (left, right) => (Number(left.stage_number) || 0) - (Number(right.stage_number) || 0),
  )
  const incomplete = stages.filter(isStageIncomplete)
  const live = incomplete.find((stage) => String(stage.status || '').toLowerCase() === 'in_progress')
  return live || incomplete[0] || stages.at(-1) || null
}

/**
 * True when Home should render pool/race standings for this stage.
 * Single-elim national events (Olympics) may ship a preview "Field" group —
 * that must not be treated as pool play.
 */
export function isHomePoolStage(stage) {
  return Boolean(stage && POOL_STAGE_FORMATS.has(stage.format) && stage.groups?.length)
}

/**
 * True when Home should render a bracket for this stage.
 */
export function isHomeBracketStage(stage) {
  return Boolean(stage && !POOL_STAGE_FORMATS.has(stage.format) && stage.bracket_games?.length)
}

/**
 * Approx series count for Home density decisions (prefer counts from slim payloads).
 */
export function homeBracketSeriesCount(stage) {
  if (!stage) {
    return 0
  }
  if (Array.isArray(stage.bracket_games) && stage.bracket_games.length) {
    const slots = new Set(stage.bracket_games.map((game) => game.bracket_slot || game.id))
    return slots.size
  }
  const bracketGames = Number(stage.bracket_game_count)
  if (Number.isFinite(bracketGames) && bracketGames > 0) {
    return bracketGames
  }
  return 0
}

/**
 * Initial BracketView round filter for Home — focus the live round on huge cups
 * (Olympics / 256-team trees) so the desk stays usable.
 */
export function homeBracketRoundFilter(stage) {
  const seriesCount = homeBracketSeriesCount(stage)
  if (seriesCount <= HOME_LARGE_BRACKET_SERIES) {
    return 'all'
  }
  const current = Number(stage?.current_bracket_round)
  if (Number.isFinite(current) && current > 0) {
    return `W|${current}`
  }
  return 'all'
}
