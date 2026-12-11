/*
 * FILE GUIDE — standingsTiebreakers.js
 * What this is: Explain W-L ties on a standings table (who, which rule, result).
 * What the user sees: Numbered notes under each standings / pool table.
 * API endpoints: Reads h2h maps from /api/standings rows, or games on a pool group.
 */

/** League / stats-only explanation ladder (no simulated TB games). */
export const STANDINGS_TIEBREAKER_LADDER = ['h2h', 'run_diff', 'runs_scored', 'runs_allowed']

/** Pool default when stage omits tiebreakers — matches backend PRESET_DEFAULT. */
export const POOL_DEFAULT_TIEBREAKER_LADDER = ['mini_table', 'h2h', 'game']

export const STANDINGS_TIEBREAKER_LABELS = {
  h2h: 'Head-to-head',
  mini_table: 'Mini-table',
  run_diff: 'Run differential',
  runs_scored: 'Runs scored',
  runs_allowed: 'Runs allowed',
  game: 'Tiebreaker game(s)',
  runs_per_out: 'Runs per out',
  seed: 'Seed / draw',
}

/**
 * Club label for a tiebreaker note (abbreviation, else name).
 */
export function tiebreakerClubLabel(row) {
  const team = row?.team || row
  return team?.abbreviation || team?.name || '—'
}

function rowId(row) {
  return row?.id ?? row?.team?.id ?? row?.team_id ?? null
}

function gamesPlayed(row) {
  return (Number(row?.wins) || 0) + (Number(row?.losses) || 0)
}

function recordKey(row) {
  return `${Number(row?.wins) || 0}-${Number(row?.losses) || 0}`
}

function h2hSlot(row, opponentId) {
  const map = row?.h2h || {}
  return map[opponentId] || map[String(opponentId)] || { wins: 0, losses: 0 }
}

function metricValue(row, criterion) {
  if (criterion === 'h2h' || criterion === 'mini_table') {
    const selfId = rowId(row)
    let wins = 0
    for (const opponentId of row.__bandIds || []) {
      if (opponentId === selfId) {
        continue
      }
      wins += Number(h2hSlot(row, opponentId).wins) || 0
    }
    return wins
  }
  if (criterion === 'run_diff') {
    return Number(row.run_diff ?? row.runDiff) || 0
  }
  if (criterion === 'runs_scored') {
    return Number(row.runs_scored) || 0
  }
  if (criterion === 'runs_allowed') {
    return -(Number(row.runs_allowed) || 0)
  }
  return 0
}

function splitBand(band, criterion) {
  const ids = band.map(rowId)
  const scored = band.map((row) => ({
    row,
    value: metricValue({ ...row, __bandIds: ids }, criterion),
  }))
  const values = [...new Set(scored.map((item) => item.value))].sort((left, right) => right - left)
  if (values.length <= 1) {
    return null
  }
  return values.map((value) => scored.filter((item) => item.value === value).map((item) => item.row))
}

function joinNames(rows) {
  return rows.map(tiebreakerClubLabel).join(' & ')
}

function twoTeamSeries(band) {
  if (!band || band.length !== 2) {
    return null
  }
  const aWins = Number(h2hSlot(band[0], rowId(band[1])).wins) || 0
  const bWins = Number(h2hSlot(band[1], rowId(band[0])).wins) || 0
  return { aWins, bWins }
}

/**
 * True when the authored ladder is only H2H / mini-table (GAC pool series).
 */
export function isOnFieldSeriesLadder(ladder) {
  return Array.isArray(ladder) && ladder.length > 0 && ladder.every((id) => id === 'h2h' || id === 'mini_table')
}

/**
 * Pool notes use the stage ladder when present; otherwise backend Default
 * (mini_table → h2h → game).
 */
export function poolTiebreakerLadder(authored) {
  if (Array.isArray(authored) && authored.length) {
    return authored.filter((id) => typeof id === 'string' && id)
  }
  return POOL_DEFAULT_TIEBREAKER_LADDER
}

function unwrapGame(wrapper) {
  return wrapper?.game || wrapper
}

function isFinalTiebreakerGame(wrapper) {
  const game = unwrapGame(wrapper)
  if (!game || game.status !== 'final') {
    return false
  }
  return game.game_type === 'tiebreaker' || Boolean(wrapper?.is_tiebreaker)
}

/**
 * Final tiebreaker games whose both sides are in the W-L band.
 */
export function finalTiebreakerGamesAmong(games = [], band = []) {
  const ids = new Set(band.map(rowId).filter((id) => id != null).map(Number))
  if (ids.size < 2) {
    return []
  }
  return (games || []).filter((wrapper) => {
    if (!isFinalTiebreakerGame(wrapper)) {
      return false
    }
    const game = unwrapGame(wrapper)
    const homeId = Number(game.home_team?.id ?? game.home_team_id)
    const awayId = Number(game.away_team?.id ?? game.away_team_id)
    return ids.has(homeId) && ids.has(awayId) && homeId !== awayId
  })
}

function labelForTeamId(band, teamId, team) {
  if (team?.abbreviation) {
    return team.abbreviation
  }
  if (team?.name) {
    return team.name
  }
  const match = band.find((row) => Number(rowId(row)) === Number(teamId))
  return match ? tiebreakerClubLabel(match) : '—'
}

function formatTbGameResult(wrapper, band) {
  const game = unwrapGame(wrapper)
  const homeId = Number(game.home_team?.id ?? game.home_team_id)
  const awayId = Number(game.away_team?.id ?? game.away_team_id)
  const homeScore = Number(game.home_score) || 0
  const awayScore = Number(game.away_score) || 0
  const homeLabel = labelForTeamId(band, homeId, game.home_team)
  const awayLabel = labelForTeamId(band, awayId, game.away_team)
  if (homeScore === awayScore) {
    return `${homeLabel} ${homeScore}-${awayScore} ${awayLabel}`
  }
  const winnerLabel = homeScore > awayScore ? homeLabel : awayLabel
  const winScore = Math.max(homeScore, awayScore)
  const loseScore = Math.min(homeScore, awayScore)
  return `${winnerLabel} wins ${winScore}-${loseScore}`
}

function tbGameNote(band, tbGames) {
  const winners = []
  const losers = []
  tbGames.forEach((wrapper) => {
    const game = unwrapGame(wrapper)
    const homeId = Number(game.home_team?.id ?? game.home_team_id)
    const awayId = Number(game.away_team?.id ?? game.away_team_id)
    const homeScore = Number(game.home_score) || 0
    const awayScore = Number(game.away_score) || 0
    if (homeScore === awayScore) {
      return
    }
    const winnerId = homeScore > awayScore ? homeId : awayId
    const loserId = homeScore > awayScore ? awayId : homeId
    winners.push(labelForTeamId(band, winnerId, homeScore > awayScore ? game.home_team : game.away_team))
    losers.push(labelForTeamId(band, loserId, homeScore > awayScore ? game.away_team : game.home_team))
  })
  return {
    involved: band.map((row) => ({
      id: rowId(row),
      abbreviation: tiebreakerClubLabel(row),
    })),
    criterion: 'game',
    criterion_label: STANDINGS_TIEBREAKER_LABELS.game,
    winners,
    losers,
    result: tbGames.map((wrapper) => formatTbGameResult(wrapper, band)).join('; '),
  }
}

function playsDecidingGames(ladder) {
  return Boolean(ladder?.includes('game') || isOnFieldSeriesLadder(ladder))
}

function prizeKey(tokens) {
  return (tokens || []).slice().sort().join('|')
}

function addPrize(prizes, rank, token) {
  if (!prizes[rank]) {
    prizes[rank] = []
  }
  prizes[rank].push(token)
}

/**
 * 1-based pool place → prize key (advancement / berth). Same key means the
 * places are interchangeable — no extra games, and no notes, needed to order them.
 */
export function buildGroupRankPrizes({
  groupSize = 0,
  groupName,
  advancementRules = [],
  isLastStage = false,
  berths = [],
} = {}) {
  const prizes = {}
  for (let rank = 1; rank <= groupSize; rank += 1) {
    prizes[rank] = []
  }
  let hasAdvance = false
  for (const rule of advancementRules) {
    if (rule?.from_group && groupName && rule.from_group !== groupName) {
      continue
    }
    hasAdvance = true
    const token = `advance:${rule.qualifier_type}:${rule.to_stage ?? ''}:${rule.to_group || ''}`
    if (rule.qualifier_type === 'top_n') {
      const spots = Math.max(1, Number(rule.spots) || 1)
      for (let rank = 1; rank <= spots && rank <= groupSize; rank += 1) {
        addPrize(prizes, rank, token)
      }
    } else if (rule.qualifier_type === 'rank_n') {
      const rank = Math.max(1, Number(rule.spots) || 1)
      if (rank <= groupSize) {
        addPrize(prizes, rank, token)
      }
    }
  }
  if (!hasAdvance && isLastStage && groupSize >= 1) {
    addPrize(prizes, 1, 'stage_champion')
  }
  for (const spot of berths) {
    const qualifierType = spot?.qualifier_type || ''
    const token = `berth:${spot.id ?? qualifierType}:${qualifierType}`
    if (qualifierType === 'group_winners') {
      addPrize(prizes, 1, token)
    } else if (qualifierType === 'group_non_winners') {
      for (let rank = 2; rank <= groupSize; rank += 1) {
        addPrize(prizes, rank, token)
      }
    } else if (qualifierType === 'finish_band') {
      const placeFrom = Math.max(1, Number(spot.place_from) || 1)
      const placeTo = Math.max(placeFrom, Number(spot.place_to) || placeFrom)
      for (let rank = placeFrom; rank <= placeTo && rank <= groupSize; rank += 1) {
        addPrize(prizes, rank, token)
      }
    }
  }
  const keys = {}
  for (let rank = 1; rank <= groupSize; rank += 1) {
    keys[rank] = prizeKey(prizes[rank])
  }
  return keys
}

/**
 * 1-based table place → prize key from playoff markers and promo/releg rules.
 * Empty keys mean the places do not matter — leave the W-L tie alone.
 */
export function buildLeagueRankPrizes(rows = [], rankField = 'standing') {
  const prizes = {}
  for (const row of rows) {
    const rank = Number(row?.[rankField] ?? row?.standing)
    if (!Number.isFinite(rank) || rank < 1) {
      continue
    }
    const tokens = []
    for (const qualification of row.qualifications || []) {
      const id = qualification.rule_id ?? qualification.rule_type
      if (id != null && id !== '') {
        tokens.push(`q:${id}`)
      }
    }
    for (const marker of row.advancement_markers || []) {
      if (marker) {
        tokens.push(`m:${marker}`)
      }
    }
    prizes[rank] = prizeKey(tokens)
  }
  return prizes
}

function leftoverHasStakes(band, stakes) {
  const prizes = stakes?.rankPrizes
  if (!prizes) {
    return true
  }
  const ranks = band
    .map((row) => Number(row.standing ?? row.pool_standing))
    .filter((rank) => rank > 0)
  if (ranks.length !== band.length) {
    return true
  }
  const lo = Math.min(...ranks)
  const hi = Math.max(...ranks)
  const first = prizes[lo] ?? ''
  for (let rank = lo + 1; rank <= hi; rank += 1) {
    if ((prizes[rank] ?? '') !== first) {
      return true
    }
  }
  return false
}

function formatResult(bands, criterion) {
  if (!bands || bands.length <= 1) {
    return 'tie'
  }
  const first = bands[0]
  const last = bands[bands.length - 1]
  if (
    (criterion === 'h2h' || criterion === 'mini_table') &&
    bands.length === 2 &&
    first.length === 1 &&
    last.length === 1
  ) {
    const winnerWins = Number(h2hSlot(first[0], rowId(last[0])).wins) || 0
    const loserWins = Number(h2hSlot(last[0], rowId(first[0])).wins) || 0
    if (winnerWins + loserWins > 0) {
      return `${tiebreakerClubLabel(first[0])} wins ${winnerWins}-${loserWins}`
    }
  }
  const winText = first.length === 1 ? `${tiebreakerClubLabel(first[0])} wins` : `${joinNames(first)} win`
  const lossText = last.length === 1 ? `${tiebreakerClubLabel(last[0])} losses` : `${joinNames(last)} loss`
  return `${winText}, ${lossText}`
}

function noteFor(band, criterion, bands) {
  return {
    involved: band.map((row) => ({
      id: rowId(row),
      abbreviation: tiebreakerClubLabel(row),
    })),
    criterion,
    criterion_label: STANDINGS_TIEBREAKER_LABELS[criterion] || criterion,
    winners: (bands?.[0] || []).map(tiebreakerClubLabel),
    losers: (bands?.length ? bands[bands.length - 1] : []).map(tiebreakerClubLabel),
    result: formatResult(bands, criterion),
  }
}

function leftoverNote(band, ladder, stakes) {
  const series = twoTeamSeries(band)
  const playGames = playsDecidingGames(ladder) && leftoverHasStakes(band, stakes)
  let criterion = 'tie'
  let criterionLabel = 'Tiebreaker'
  let result = 'tie'
  if (series && series.aWins === series.bWins && series.aWins + series.bWins > 0) {
    if (playGames) {
      criterion = 'game'
      criterionLabel = STANDINGS_TIEBREAKER_LABELS.game
      result = `${series.aWins}-${series.bWins}, deciding game`
    } else {
      result = `${series.aWins}-${series.bWins}`
    }
  } else if (playGames && band.length >= 3) {
    criterion = 'game'
    criterionLabel = STANDINGS_TIEBREAKER_LABELS.game
    result = 'deciding mini-table games'
  }
  return {
    involved: band.map((row) => ({
      id: rowId(row),
      abbreviation: tiebreakerClubLabel(row),
    })),
    criterion,
    criterion_label: criterionLabel,
    winners: [],
    losers: [],
    result,
  }
}

function walkBand(band, ladder, startIndex, notes, stakes) {
  if (band.length < 2) {
    return
  }
  if (!leftoverHasStakes(band, stakes)) {
    return
  }
  // Observed final TB games decide the knot — prefer over RD / leftover copy.
  const tbGames = finalTiebreakerGamesAmong(stakes.games, band)
  if (tbGames.length) {
    notes.push(tbGameNote(band, tbGames))
    return
  }
  for (let index = startIndex; index < ladder.length; index += 1) {
    const criterion = ladder[index]
    if (criterion === 'game' || criterion === 'seed' || criterion === 'draw') {
      continue
    }
    const bands = splitBand(band, criterion)
    if (!bands) {
      continue
    }
    notes.push(noteFor(band, criterion, bands))
    bands.forEach((next) => walkBand(next, ladder, index + 1, notes, stakes))
    return
  }
  notes.push(leftoverNote(band, ladder, stakes))
}

/**
 * Notes for W-L knots that can change a playoff, berth, or advancement spot.
 * Skips groups that have not played a game yet, and knots with no stakes.
 * Pass stakes.games (pool group games) so final tiebreaker games are attributed.
 */
export function explainStandingsTiebreakers(rows = [], ladder = STANDINGS_TIEBREAKER_LADDER, stakes = {}) {
  const notes = []
  const byRecord = new Map()
  rows.forEach((row) => {
    if (rowId(row) == null || gamesPlayed(row) <= 0) {
      return
    }
    const key = recordKey(row)
    if (!byRecord.has(key)) {
      byRecord.set(key, [])
    }
    byRecord.get(key).push(row)
  })
  for (const band of byRecord.values()) {
    walkBand(band, ladder, 0, notes, stakes)
  }
  return notes
}

/**
 * Pairwise H2H from pool/group games (skips tiebreaker exhibitions).
 */
export function h2hFromPoolGames(games = [], teamIds = []) {
  const idSet = new Set(teamIds.map((id) => Number(id)))
  const maps = {}
  idSet.forEach((id) => {
    maps[id] = {}
  })
  games.forEach((wrapper) => {
    const game = wrapper?.game || wrapper
    if (!game || game.status !== 'final' || game.game_type === 'tiebreaker' || wrapper?.is_tiebreaker) {
      return
    }
    const homeId = Number(game.home_team?.id ?? game.home_team_id)
    const awayId = Number(game.away_team?.id ?? game.away_team_id)
    if (!idSet.has(homeId) || !idSet.has(awayId) || homeId === awayId) {
      return
    }
    const homeScore = Number(game.home_score) || 0
    const awayScore = Number(game.away_score) || 0
    if (homeScore === awayScore) {
      return
    }
    const bump = (teamId, opponentId, won) => {
      const slot = maps[teamId][opponentId] || { wins: 0, losses: 0 }
      maps[teamId][opponentId] = slot
      maps[teamId][String(opponentId)] = slot
      if (won) {
        slot.wins += 1
      } else {
        slot.losses += 1
      }
    }
    const homeWon = homeScore > awayScore
    bump(homeId, awayId, homeWon)
    bump(awayId, homeId, !homeWon)
  })
  return maps
}
