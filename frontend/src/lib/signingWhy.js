/*
 * FILE GUIDE — signingWhy.js
 * What this is: Pure helpers for offseason "why signed" display (SIM-518).
 * What the user sees: Destination + optional top deciding-factor highlight text.
 * API endpoints: None; formats payload.why / free_agency.signing_details.
 */

export const PRE_CONFIRM_SIGNINGS_NOTE =
  'Signings are decided when you confirm the offseason.'

export const EMPTY_SIGNINGS_NOTE = 'No signings recorded this offseason.'

export const NO_HIGHLIGHT_NOTE = 'No deciding-factor highlight.'

/**
 * Resolve destination club label from a signing detail or transaction row.
 */
export function signingDestination(row) {
  if (!row || typeof row !== 'object') {
    return null
  }
  if (typeof row.team === 'string' && row.team.trim()) {
    return row.team.trim()
  }
  if (row.team && typeof row.team === 'object') {
    const name = [row.team.name, row.team.nick_name].filter(Boolean).join(' ').trim()
    if (name) {
      return name
    }
  }
  const payload = row.payload && typeof row.payload === 'object' ? row.payload : null
  if (payload && typeof payload.team === 'string' && payload.team.trim()) {
    return payload.team.trim()
  }
  if (row.team_id != null) {
    return `Team ${row.team_id}`
  }
  return null
}

/**
 * Resolve player display name from a signing detail or transaction row.
 */
export function signingPlayerName(row) {
  if (!row || typeof row !== 'object') {
    return null
  }
  if (typeof row.player === 'string' && row.player.trim()) {
    return row.player.trim()
  }
  if (row.player && typeof row.player === 'object' && row.player.name) {
    return String(row.player.name)
  }
  if (typeof row.headline === 'string' && row.headline.includes(' signed by ')) {
    return row.headline.split(' signed by ', 1)[0]
  }
  if (row.player_id != null) {
    return `Player ${row.player_id}`
  }
  return null
}

/**
 * Extract why payload from a signing detail or transaction row.
 */
export function signingWhyPayload(row) {
  if (!row || typeof row !== 'object') {
    return null
  }
  if (row.why && typeof row.why === 'object') {
    return row.why
  }
  if (row.payload && typeof row.payload === 'object' && row.payload.why && typeof row.payload.why === 'object') {
    return row.payload.why
  }
  if (row.kind != null || row.top_factor !== undefined) {
    return {
      kind: row.kind ?? null,
      top_factor: row.top_factor ?? null,
      runner_up: row.runner_up ?? null,
      runner_up_team_id: row.runner_up_team_id ?? null,
    }
  }
  return null
}

/**
 * Concise "Why signed" line when a top factor exists; otherwise null.
 */
export function formatWhySignedLine(row, { includePrefix = true } = {}) {
  const why = signingWhyPayload(row)
  const top = why?.top_factor
  if (!top || typeof top !== 'object' || !top.label) {
    return null
  }
  const label = String(top.label).trim()
  if (!label) {
    return null
  }
  const runnerUp =
    (typeof why.runner_up === 'string' && why.runner_up.trim()) ||
    (typeof row?.runner_up === 'string' && row.runner_up.trim()) ||
    ''
  const base = runnerUp ? `${label} (over ${runnerUp})` : label
  return includePrefix ? `Why signed: ${base}` : base
}

/**
 * One-line summary for post-confirm / ledger list rows.
 */
export function formatSigningSummaryLine(row, { showMutedNoHighlight = false } = {}) {
  const player = signingPlayerName(row) || 'Player'
  const destination = signingDestination(row)
  const where = destination ? ` → ${destination}` : ''
  const position =
    row?.position ||
    (row?.payload && typeof row.payload === 'object' ? row.payload.position : null) ||
    (row?.player && typeof row.player === 'object' ? row.player.position : null)
  const pos = position ? ` (${position})` : ''
  const whyLine = formatWhySignedLine(row, { includePrefix: false })
  if (whyLine) {
    return `${player}${pos}${where} — ${whyLine}`
  }
  if (showMutedNoHighlight) {
    return `${player}${pos}${where} — ${NO_HIGHLIGHT_NOTE}`
  }
  return `${player}${pos}${where}`
}

/**
 * Ledger deep-link for season signings.
 */
export function signingsLedgerHref(season) {
  const params = new URLSearchParams()
  if (season != null && season !== '') {
    params.set('season', String(season))
  }
  params.set('type', 'sign')
  return `/transactions?${params.toString()}`
}
