/*
 * FILE GUIDE — simResults.js
 * What this is: Parsers for simulation API responses — headlines, games, counts.
 * What the user sees: Sim notice banner after advancing the calendar.
 * API endpoints: Consumes POST /api/sim/* payloads
 */
/**
 * Recursively count games mentioned in a sim payload object.
 */
function countGamesInObject(payload) {
  if (!payload || typeof payload !== 'object') {
    return 0
  }

  let games = 0
  if (typeof payload.games_simulated === 'number') {
    games += payload.games_simulated
  }
  if (Array.isArray(payload.games)) {
    games += payload.games.length
  }
  if (Array.isArray(payload.bracket_games)) {
    games += payload.bracket_games.length
  }
  if (Array.isArray(payload.groups)) {
    games += payload.groups.reduce(
      (count, group) => count + (Array.isArray(group.games) ? group.games.length : 0),
      0,
    )
  }
  if (payload.details && typeof payload.details === 'object') {
    games += countGamesInObject(payload.details)
  }
  // Plain: bulk sim responses nest the real payload under last_event
  if (payload.last_event && typeof payload.last_event === 'object') {
    games += countGamesInObject(payload.last_event)
  }

  return games
}

/**
 * Pull highlight headlines from a sim API response.
 */
export function extractHighlightsFromPayload(payload) {
  if (!payload || typeof payload !== 'object') {
    return []
  }
  if (Array.isArray(payload.highlights) && payload.highlights.length) {
    return payload.highlights
  }
  if (Array.isArray(payload.payload?.highlights) && payload.payload.highlights.length) {
    return payload.payload.highlights
  }
  if (Array.isArray(payload.last_event?.highlights) && payload.last_event.highlights.length) {
    return payload.last_event.highlights
  }
  return []
}

/**
 * Best single headline string from a sim response.
 */
export function primarySimHeadline(payload) {
  const highlights = extractHighlightsFromPayload(payload)
  if (highlights.length) {
    return highlights[0].headline
  }
  return payload?.headline || payload?.message || null
}

/**
 * Total games simulated across a nested sim payload.
 */
export function countGamesInPayload(payload) {
  if (!payload) {
    return 0
  }
  if (Array.isArray(payload)) {
    return payload.reduce((count, value) => count + countGamesInPayload(value), 0)
  }
  if (typeof payload !== 'object') {
    return 0
  }

  return (
    countGamesInObject(payload) +
    Object.values(payload).reduce((count, value) => {
      if (value && typeof value === 'object' && !Array.isArray(value)) {
        const nestedKeys = new Set(['phase', 'phase_day', 'display_day', 'message', 'headline', 'event_type'])
        if (Object.keys(value).some((key) => !nestedKeys.has(key))) {
          return count + countGamesInPayload(value)
        }
      }
      return count
    }, 0)
  )
}

/**
 * Extract the games array from a sim response.
 */
export function extractGamesFromPayload(payload) {
  if (!payload || typeof payload !== 'object') {
    return []
  }
  if (Array.isArray(payload.games) && payload.games.length) {
    return payload.games
  }
  if (payload.details?.games?.length) {
    return payload.details.games
  }
  if (payload.last_event?.games?.length) {
    return payload.last_event.games
  }
  return []
}

/**
 * Structured summary of phase, message, games from sim result.
 */
export function summarizeSimPayload(payload, resultType) {
  const phase = payload?.phase || payload?.current_phase || null
  const phaseDay = payload?.phase_day ?? payload?.day ?? null
  const highlights = extractHighlightsFromPayload(payload)
  const message = highlights[0]?.headline || payload?.message || payload?.headline || null
  const stepsAdvanced = payload?.steps_advanced ?? null
  const gamesCount = countGamesInPayload(payload)
  const games = extractGamesFromPayload(payload)
  const isBulk = resultType === 'bulk_advance' || (stepsAdvanced !== null && stepsAdvanced > 0)

  return {
    phase,
    phaseDay,
    message,
    highlights,
    stepsAdvanced,
    gamesCount,
    games,
    isBulk,
  }
}

/**
 * SIM-508: normalize the backend's latest-job digest for Home.
 *
 * `payload` is the response from GET /api/results/latest. Returns
 * { job, entries } where entries are bounded and each has
 * { headline, href, kind, season }.
 */
export function extractLatestDigest(payload) {
  const digest = payload?.digest
  if (!digest || typeof digest !== 'object') {
    return { job: null, entries: [] }
  }
  const job = digest.job && typeof digest.job === 'object' ? digest.job : null
  const entries = Array.isArray(digest.entries)
    ? digest.entries
        .filter((entry) => entry && typeof entry === 'object' && entry.headline)
        .map((entry) => ({
          headline: String(entry.headline),
          href: typeof entry.href === 'string' && entry.href ? entry.href : null,
          kind: entry.kind || 'highlight',
          season: entry.season ?? null,
          gameId: entry.game_id ?? null,
          tournamentId: entry.tournament_id ?? null,
          leagueId: entry.league_id ?? null,
        }))
    : []
  return { job, entries }
}

/**
 * True when the digest belongs to a different save than the one Home loaded.
 * Home passes the active save id from the JSON cache namespace.
 */
export function digestBelongsToSave(digest, saveId) {
  if (!digest || !saveId || saveId === 'none') {
    return true
  }
  const digestSave = digest.saveId ?? digest.save_id ?? null
  return digestSave == null || String(digestSave) === String(saveId)
}
