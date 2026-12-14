/*
 * FILE GUIDE — qualifyingTiebreakers.js
 * What this is: Display helpers for runtime GAC qualifying tiebreaker stages (SIM-51, SIM-568).
 * Overlapping ties play one after another, so a tournament can have more than one
 * tiebreaker stage (stage numbers -1, 0, ...). Later ties show as waiting until the
 * earlier tie is decided.
 */

/** Stage panel title; every qualifying tiebreaker wave reads as Stage 0. */
export function qualifyingStageTitle(stage, tournament) {
  const number = Number(stage?.stage_number)
  const name = String(stage?.name || '')
  if (number > 0 || !name.includes('Qualifying Tiebreaker')) {
    return `Stage ${stage?.stage_number}: ${stage?.name}`
  }
  const abbr = tournament?.type === 'gac' ? 'GAC' : tournament?.abbreviation || name.split(' ')[0] || 'Tournament'
  const wave = Number(stage?.config?.tiebreaker_wave || 0)
  const waveCount = Number(stage?.config?.tiebreaker_wave_count || 0)
  const suffix = waveCount > 1 && wave > 0 ? ` (${wave} of ${waveCount})` : ''
  return `Stage 0: ${abbr} Qualifying Tiebreaker${suffix}`
}

function joinNames(names) {
  const list = (names || []).filter(Boolean)
  if (list.length <= 1) {
    return list.join('')
  }
  return `${list.slice(0, -1).join(', ')} and ${list[list.length - 1]}`
}

/**
 * Plain-language notes for ties that are waiting on an earlier tie, or that were
 * not needed once it finished. Returns [{ key, name, status, text }].
 */
export function qualifyingTiebreakerNotes(stage) {
  const config = stage?.config || {}
  const notes = []
  for (const row of config.waiting_groups || []) {
    const spots = Number(row.spots || 1)
    const spotLabel = spots === 1 ? '1 spot' : `${spots} spots`
    const waitingOn = joinNames(row.waiting_on)
    const clubs = joinNames(row.candidate_team_names)
    notes.push({
      key: `waiting-${row.name}`,
      name: row.name,
      status: 'waiting',
      text: `Waiting${waitingOn ? ` on the ${waitingOn} tiebreaker` : ''}. ${clubs ? `${clubs} ` : ''}play for ${spotLabel} once it is decided; a club that wins there drops out of this tie.`.trim(),
    })
  }
  for (const row of config.skipped_groups || []) {
    const parts = []
    const direct = joinNames(row.qualified_team_names)
    const backfilled = joinNames(row.backfilled_team_names)
    if (direct) {
      parts.push(`${direct} qualified directly`)
    }
    if (backfilled) {
      parts.push(`${backfilled} filled the open spot as next finishers`)
    }
    if ((row.replayed_team_ids || []).length) {
      parts.push('the next finishers are still tied and play below')
    }
    notes.push({
      key: `skipped-${row.name}`,
      name: row.name,
      status: 'not needed',
      text: `Tie not needed after the earlier tiebreaker${parts.length ? `: ${parts.join('; ')}` : ''}.`,
    })
  }
  return notes
}
