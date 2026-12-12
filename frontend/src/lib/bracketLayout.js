/*
 * FILE GUIDE — bracketLayout.js
 * What this is: Bracket slot parsing, series math, and SVG layout coordinates.
 * What the user sees: Tournament bracket diagrams with rounds and connector lines.
 * API endpoints: None; layout for games from /api/tournaments/:id
 */
// --- Section: Imports ---
import { getBrandRowStyle, groupBy } from './format.js'

/**
 * Standings-bar paint for bracket matchup rows — same path as pool/league tables
 * so national and club brackets match standings (SIM-356).
 */
export function bracketTeamRowStyle(team) {
  if (!team) {
    return undefined
  }
  const brand = getBrandRowStyle(team)
  return {
    ...brand,
    // Clear left stripe bars so logo/name sit in the wash, not under the stripes.
    paddingLeft: 'calc(0.75rem + (var(--brand-bar-count, 0) * var(--brand-bar-size, 0px)))',
  }
}

/**
 * Parse bracket slot code like W-R2-M3 or B0-W-R1-M1 into tree, round, match.
 * Independent multi-bracket stages prefix slots with B{n}-.
 */
export function parseBracketSlot(slot) {
  const normalized = String(slot || '')
  const independent = normalized.match(/^B(\d+)-(.+)$/i)
  const bracketIndex = independent ? Number(independent[1]) : null
  const body = independent ? independent[2] : normalized

  const gfMatch = body.match(/^GF-M(\d+)$/i)
  if (gfMatch) {
    return { tree: 'GF', round: Number(gfMatch[1]), matchIndex: 1, bracketIndex }
  }
  const match = body.match(/^([WL]\d?)-R(\d+)-M(\d+)$/i)
  if (!match) {
    const legacy = body.match(/^R(\d+)-M(\d+)$/i)
    if (legacy) {
      return {
        tree: 'W',
        round: Number(legacy[1]),
        matchIndex: Number(legacy[2]),
        bracketIndex,
      }
    }
    return { tree: 'W', round: 1, matchIndex: 1, bracketIndex }
  }
  return {
    tree: match[1].toUpperCase(),
    round: Number(match[2]),
    matchIndex: Number(match[3]),
    bracketIndex,
  }
}

/**
 * Head-start series wins (e.g. higher seed starts up 1-0) attached by the API.
 */
export function seriesHandicapFor(games = []) {
  const handicap = games.find((item) => item.series_handicap)?.series_handicap
  return handicap && handicap.team_id != null ? handicap : null
}

/**
 * Count series wins per team from a list of bracket games.
 * Includes any configured head-start wins (series handicap).
 */
export function summarizeSeriesGames(games = []) {
  const totals = {}
  const handicap = seriesHandicapFor(games)
  if (handicap) {
    totals[handicap.team_id] = handicap.wins || 0
  }
  games.forEach((item) => {
    const game = item.game || item
    if (game.status !== 'final') {
      return
    }
    const winnerId = game.home_score > game.away_score ? game.home_team?.id : game.away_team?.id
    if (winnerId != null) {
      totals[winnerId] = (totals[winnerId] || 0) + 1
    }
  })
  return totals
}

/**
 * True if either team has enough wins to clinch the series.
 */
export function seriesDecided(games = [], winsNeeded = 1) {
  const totals = summarizeSeriesGames(games)
  return Object.values(totals).some((count) => count > winsNeeded / 2)
}

/**
 * Tennis / box-score columns for a series: one cell per game up to bestOf.
 * Scores are oriented to top/bottom display teams (not raw away/home).
 */
export function buildSeriesScoreColumns(
  games = [],
  bestOf = null,
  { topTeamId = null, bottomTeamId = null } = {},
) {
  const sorted = [...games].sort(
    (left, right) => (left.series_game_number || 0) - (right.series_game_number || 0),
  )
  const configured = Number(bestOf)
  const length = Math.max(
    Number.isFinite(configured) && configured > 0 ? configured : 0,
    sorted.length,
    1,
  )

  return Array.from({ length }, (_, index) => {
    const item = sorted[index] || null
    const game = item?.game || item || null
    const gameId = game?.id ?? item?.id ?? null
    const gameNumber = Number(item?.series_game_number) || index + 1
    const status = game?.status || (item ? 'preview' : 'pending')
    const hasScores =
      Boolean(game) &&
      (status === 'final' || status === 'in_progress') &&
      game.away_score != null &&
      game.home_score != null

    if (!hasScores) {
      return {
        gameNumber,
        gameId,
        status,
        topScore: null,
        bottomScore: null,
        played: false,
        topWon: false,
        bottomWon: false,
      }
    }

    const awayId = game.away_team?.id
    const homeId = game.home_team?.id
    const flipToHomeOnTop =
      (topTeamId != null && topTeamId === homeId) ||
      (bottomTeamId != null && bottomTeamId === awayId)
    const topScore = flipToHomeOnTop ? game.home_score : game.away_score
    const bottomScore = flipToHomeOnTop ? game.away_score : game.home_score

    return {
      gameNumber,
      gameId,
      status,
      topScore,
      bottomScore,
      played: true,
      topWon: Number(topScore) > Number(bottomScore),
      bottomWon: Number(bottomScore) > Number(topScore),
    }
  })
}

/**
 * Single-round flat matchup grid density (filtered-round view only).
 * Always 3-wide on desktop — including Bo≥5 — with 2-col tablet / 1-col mobile (SIM-470).
 * bestOf is kept for call-site stability; it no longer shrinks the grid.
 * Keep columns wide enough that a bold 20-char compact name can show (SIM-431).
 */
export function matchupGridClassName() {
  return 'grid gap-4 grid-cols-1 sm:grid-cols-2 lg:grid-cols-3'
}

/**
 * Tree/chart layout sizing from series length.
 * Column width reserves ~20ch of bold compact label (SIM-431) plus logo/seed/scores.
 */
export function chartLayoutForBestOf(bestOf) {
  const length = Number(bestOf)
  const games = Number.isFinite(length) && length > 0 ? length : 1
  // Bold ~20ch at compact text-[13px] (~9.8px/ch) — wider than SIM-420's 168 normal-weight strip.
  const nameStrip = 196
  const chrome = 104
  const scoreStrip = (games + 1) * 28
  // Floor/ceiling keep the nameStrip budget intact for 1G…Bo7 (do not re-squeeze bold 20ch).
  const columnWidth = Math.round(Math.min(540, Math.max(350, nameStrip + chrome + scoreStrip)))
  // Compact tree cards: score columns grow *width*, not height. One height for all best-of
  // lengths so Bo5/Bo7 do not leave an empty band under the two team rows (SIM-472).
  // Chrome ≈ header 28 + 2×(12 pad + 32 logo) + 1 divider = 117; +slack for overflow-hidden (SIM-420).
  const matchHeight = 132
  return {
    matchHeight,
    columnWidth,
    roundGap: games <= 1 ? 48 : 64,
    nodeGap: 16,
  }
}

/**
 * Group bracket games into series objects with metadata.
 */
export function buildBracketSeries(games = []) {
  const bySlot = groupBy(games, (item) => item.bracket_slot || `W-R${item.round_number || 1}-M1`)
  return Object.entries(bySlot)
    .map(([slot, slotGames]) => {
      const { tree, round, matchIndex, bracketIndex } = parseBracketSlot(slot)
      const sortedGames = [...slotGames].sort(
        (left, right) => (left.series_game_number || 0) - (right.series_game_number || 0),
      )
      const firstGame = sortedGames[0]?.game || sortedGames[0]
      // Prefer a row that already has both teams (scheduled/final), not an empty preview.
      const teamsRow = sortedGames.find((item) => {
        const game = item.game || item
        return game?.away_team || game?.home_team
      })
      const teamsSource = teamsRow?.game || teamsRow || firstGame
      const wins = summarizeSeriesGames(sortedGames)
      const configuredBestOf = Number(sortedGames.find((item) => item.best_of != null)?.best_of) || null
      const apiRoundLabel = sortedGames.find((item) => item.round_label)?.round_label || null
      const statuses = sortedGames.map((item) => (item.game || item)?.status).filter(Boolean)
      let seriesStatus = 'preview'
      if (statuses.some((status) => status === 'in_progress')) {
        seriesStatus = 'in_progress'
      } else if (statuses.some((status) => status === 'scheduled')) {
        seriesStatus = 'scheduled'
      } else if (statuses.length && statuses.every((status) => status === 'final')) {
        seriesStatus = 'final'
      } else if (statuses.some((status) => status === 'final')) {
        seriesStatus = 'in_progress'
      }
      const playableGame = sortedGames.find((item) => (item.game || item)?.id != null)
      const pairLossesRow = sortedGames.find((item) => item.pair_losses && typeof item.pair_losses === 'object')
      const pairLosses = pairLossesRow?.pair_losses
        ? Object.fromEntries(
            Object.entries(pairLossesRow.pair_losses).map(([teamId, losses]) => [
              Number(teamId),
              Number(losses),
            ]),
          )
        : null
      return {
        slot,
        tree,
        round,
        matchIndex,
        bracketIndex,
        bestOf: configuredBestOf,
        games: sortedGames,
        awayTeam: teamsSource?.away_team,
        homeTeam: teamsSource?.home_team,
        wins,
        decided: seriesDecided(sortedGames, configuredBestOf || 1),
        firstGameId: playableGame?.game?.id ?? playableGame?.id ?? firstGame?.id,
        roundLabel: apiRoundLabel,
        seriesStatus,
        // GF: losses frozen at pairing time (not live bracket_losses).
        pairLosses,
      }
    })
    .sort(
      (left, right) =>
        (left.bracketIndex ?? -1) - (right.bracketIndex ?? -1) ||
        left.tree.localeCompare(right.tree) ||
        left.round - right.round ||
        left.matchIndex - right.matchIndex,
    )
}

/**
 * Split series into independent mini-brackets when slots use B{n}- prefixes.
 */
export function groupBracketSeriesByIndependentBracket(series = []) {
  const indexes = [
    ...new Set(series.map((entry) => entry.bracketIndex).filter((value) => value != null)),
  ].sort((left, right) => left - right)
  if (!indexes.length) {
    return [{ bracketIndex: null, series }]
  }
  return indexes.map((bracketIndex) => ({
    bracketIndex,
    series: series.filter((entry) => entry.bracketIndex === bracketIndex),
  }))
}

/**
 * Split series into winners, losers, or grand final trees.
 */
export function groupBracketSeriesByTree(series = []) {
  return groupBy(series, (entry) => entry.tree || 'W')
}

export const BRACKET_TREE_LABELS = {
  W: 'Winners Bracket',
  L: 'Losers Bracket',
  L1: 'Middle Bracket',
  L2: 'Losers Bracket',
  GF: 'Grand Finals',
}

/** Classic single-elim only has a W tree — avoid double-elim "Winners" chrome. */
export function bracketTreeTitle(tree, { treesPresent = [] } = {}) {
  const key = tree || 'W'
  const onlyWinners =
    key === 'W' &&
    Array.isArray(treesPresent) &&
    treesPresent.length > 0 &&
    treesPresent.every((entry) => entry === 'W')
  if (onlyWinners) {
    return 'Bracket'
  }
  return BRACKET_TREE_LABELS[key] || key
}

/**
 * Map team id → recorded multi-elim losses from stage entry payloads (`bracket_losses`).
 */
export function lossesByTeamIdFromEntries(entries = []) {
  return Object.fromEntries(
    (entries || [])
      .filter((entry) => entry?.team?.id != null && typeof entry.bracket_losses === 'number')
      .map((entry) => [entry.team.id, entry.bracket_losses]),
  )
}

/**
 * Named late-round title when this round is within `fromEnd` of the tree final.
 * fromEnd 0 = finals, 1 = semis, 2 = quarters.
 */
function lateRoundLabel(roundNumber, maxRound, namesFromEnd) {
  if (maxRound == null || !Number.isFinite(roundNumber) || !Number.isFinite(maxRound)) {
    return null
  }
  const fromEnd = maxRound - roundNumber
  if (fromEnd < 0 || fromEnd >= namesFromEnd.length) {
    return null
  }
  return namesFromEnd[fromEnd]
}

/**
 * Human label for a bracket round (Semifinals, Losers Finals, Grand Finals, etc.).
 * Prefer an API-provided label when present (uses full blueprint max rounds).
 */
export function roundLabel(roundNumber, { tree = 'W', maxRound = null, apiLabel = null } = {}) {
  if (apiLabel) {
    return apiLabel
  }

  if (tree === 'GF') {
    return roundNumber === 1 ? 'Grand Finals' : `Grand Finals · Game ${roundNumber}`
  }

  if (tree === 'L1') {
    return (
      lateRoundLabel(roundNumber, maxRound, [
        'Middle Bracket Finals',
        'Middle Bracket Semifinals',
        'Middle Bracket Quarterfinals',
      ]) || `Middle Round ${roundNumber}`
    )
  }

  if (tree === 'L' || tree === 'L2') {
    if (roundNumber <= 0) {
      return 'Losers Play-In'
    }
    return (
      lateRoundLabel(roundNumber, maxRound, [
        'Losers Finals',
        'Losers Semifinals',
        'Losers Quarterfinals',
      ]) || `Losers Round ${roundNumber}`
    )
  }

  // Multi-elim default. Classic SE serializers send apiLabel "Finals" instead.
  return (
    lateRoundLabel(roundNumber, maxRound, ['Winner Finals', 'Semifinals', 'Quarterfinals']) ||
    `Round ${roundNumber}`
  )
}

/**
 * Legacy helper: losers/middle used to force column layout.
 * Kept for callers; always false so L / L1 / L2 prefer the tree layout (SIM-352).
 */
export function isCompactBracketTree() {
  return false
}

/**
 * True when any two nodes in the same round overlap vertically.
 */
export function treeLayoutHasOverlap(layout, { minGap = 0 } = {}) {
  if (!layout?.rounds?.length) {
    return false
  }
  const matchHeight = layout.matchHeight || 0
  return layout.rounds.some(({ nodes }) => {
    const sorted = [...nodes].sort((left, right) => left.top - right.top)
    for (let index = 1; index < sorted.length; index += 1) {
      if (sorted[index].top + 0.01 < sorted[index - 1].top + matchHeight + minGap) {
        return true
      }
    }
    return false
  })
}

/**
 * Tree layout is usable when nodes do not overlap and round sizes never grow
 * mid-bracket (expansion rounds are clearer as columns).
 */
export function treeLayoutIsFeasible(layout) {
  if (!layout?.rounds?.length) {
    return true
  }
  if (treeLayoutHasOverlap(layout)) {
    return false
  }
  for (let index = 1; index < layout.rounds.length; index += 1) {
    if (layout.rounds[index].nodes.length > layout.rounds[index - 1].nodes.length) {
      return false
    }
  }
  return true
}

/**
 * Feeder match indexes in the previous round for a parent slot.
 * Handles 1:1 drop-in rounds, N:1 consolidations, and a proportional fallback.
 */
export function feederMatchIndexes(parentMatchIndex, prevCount, nextCount) {
  if (prevCount < 1 || nextCount < 1 || parentMatchIndex < 1) {
    return []
  }
  if (prevCount === nextCount) {
    return [parentMatchIndex]
  }
  if (prevCount > nextCount && prevCount % nextCount === 0) {
    const groupSize = prevCount / nextCount
    const first = (parentMatchIndex - 1) * groupSize + 1
    return Array.from({ length: groupSize }, (_, offset) => first + offset)
  }
  // Irregular: map parent into the previous round by share of the column.
  const approx = Math.round(((parentMatchIndex - 0.5) / nextCount) * prevCount)
  return [Math.max(1, Math.min(prevCount, approx || 1))]
}

/**
 * Compute x/y positions for a flat column bracket layout.
 */
export function layoutBracketColumns(
  series = [],
  { matchHeight = 56, columnWidth = 220, roundGap = 56, nodeGap = 12 } = {},
) {
  if (!series.length) {
    return { rounds: [], width: 0, height: 0, matchHeight, columnWidth, roundGap, nodeGap, tree: 'W', layoutMode: 'columns' }
  }

  const tree = series[0]?.tree || 'W'
  const byRound = groupBy(series, (item) => item.round)
  const roundNumbers = Object.keys(byRound)
    .map(Number)
    .sort((left, right) => left - right)

  let maxColumnHeight = 0
  const rounds = roundNumbers.map((roundNumber) => {
    const roundSeries = [...byRound[roundNumber]].sort((left, right) => left.matchIndex - right.matchIndex)
    const nodes = roundSeries.map((entry, index) => {
      const top = index * (matchHeight + nodeGap)
      return { ...entry, top }
    })
    const columnHeight =
      roundSeries.length > 0 ? roundSeries.length * matchHeight + (roundSeries.length - 1) * nodeGap : 0
    maxColumnHeight = Math.max(maxColumnHeight, columnHeight)
    return { round: roundNumber, nodes }
  })

  const width = roundNumbers.length * columnWidth + Math.max(roundNumbers.length - 1, 0) * roundGap

  return {
    rounds,
    width,
    height: maxColumnHeight,
    matchHeight,
    columnWidth,
    roundGap,
    nodeGap,
    tree,
    layoutMode: 'columns',
  }
}

/**
 * Compute positions for a traditional tree bracket layout.
 * Places round 1 flush, then aligns 1:1 drop-in rounds and centers N:1 consolidations
 * so losers / middle brackets converge like winners (SIM-352).
 */
export function layoutBracketTree(series = [], { matchHeight = 56, columnWidth = 220, roundGap = 56 } = {}) {
  if (!series.length) {
    return { rounds: [], width: 0, height: 0, matchHeight, columnWidth, roundGap, tree: 'W', layoutMode: 'tree' }
  }

  const tree = series[0]?.tree || 'W'
  const byRound = groupBy(series, (item) => item.round)
  const roundNumbers = Object.keys(byRound)
    .map(Number)
    .sort((left, right) => left - right)
  const round1Count = byRound[roundNumbers[0]]?.length || 1
  const nodeByKey = new Map()
  const rounds = []

  roundNumbers.forEach((roundNumber, roundIndex) => {
    const roundSeries = [...byRound[roundNumber]].sort((left, right) => left.matchIndex - right.matchIndex)

    if (roundIndex === 0) {
      const nodes = roundSeries.map((entry, index) => {
        const node = { ...entry, top: index * matchHeight }
        nodeByKey.set(`${roundNumber}-${entry.matchIndex}`, node)
        return node
      })
      rounds.push({ round: roundNumber, nodes })
      return
    }

    const prevRound = rounds[roundIndex - 1]
    const prevCount = prevRound.nodes.length
    const nextCount = roundSeries.length

    const nodes = roundSeries.map((entry) => {
      let top
      if (nextCount === prevCount) {
        const feeder = nodeByKey.get(`${prevRound.round}-${entry.matchIndex}`)
        top = feeder ? feeder.top : (entry.matchIndex - 1) * matchHeight
      } else if (prevCount > nextCount && prevCount % nextCount === 0) {
        const feeders = feederMatchIndexes(entry.matchIndex, prevCount, nextCount)
          .map((matchIndex) => nodeByKey.get(`${prevRound.round}-${matchIndex}`))
          .filter(Boolean)
        if (feeders.length) {
          const firstTop = Math.min(...feeders.map((node) => node.top))
          const lastTop = Math.max(...feeders.map((node) => node.top))
          top = (firstTop + lastTop) / 2
        } else {
          top = (entry.matchIndex - 1) * matchHeight
        }
      } else if (nextCount > prevCount) {
        const prevTops = prevRound.nodes.map((node) => node.top)
        const spanTop = Math.min(...prevTops)
        const spanBottom = Math.max(...prevTops) + matchHeight
        const usable = Math.max(spanBottom - spanTop, nextCount * matchHeight)
        const step = nextCount > 1 ? usable / nextCount : usable
        top = spanTop + (entry.matchIndex - 1) * step + (step - matchHeight) / 2
      } else {
        const prevTops = prevRound.nodes.map((node) => node.top)
        const spanTop = Math.min(...prevTops)
        const spanBottom = Math.max(...prevTops)
        const t = nextCount === 1 ? 0.5 : (entry.matchIndex - 1) / (nextCount - 1)
        top = spanTop + t * (spanBottom - spanTop)
      }

      const node = { ...entry, top }
      nodeByKey.set(`${roundNumber}-${entry.matchIndex}`, node)
      return node
    })

    rounds.push({ round: roundNumber, nodes })
  })

  // Height from actual node bottoms so stacked R1 cards define the lane height.
  const height = Math.max(
    matchHeight,
    ...rounds.flatMap(({ nodes }) => nodes.map((node) => node.top + matchHeight)),
  )
  const width = roundNumbers.length * columnWidth + (roundNumbers.length - 1) * roundGap

  return { rounds, width, height, matchHeight, columnWidth, roundGap, round1Count, tree, layoutMode: 'tree' }
}

/**
 * SIM-428 Option C: visually collapse L2 R1+R2 into one column when R3 exists.
 * Pairing / blueprint rounds stay unchanged — display only.
 */
export function shouldCollapseL2OpeningRounds(series = []) {
  if (!series.length || series[0]?.tree !== 'L2') {
    return false
  }
  const rounds = new Set(series.map((entry) => entry.round))
  // Play-in series live in round 0. Collapsing R1+R2 would drop that column.
  if (rounds.has(0)) {
    return false
  }
  return rounds.has(1) && rounds.has(2) && rounds.has(3)
}

/**
 * Shared header for the collapsed L2 opening column (blueprint R1 + R2).
 */
export function collapsedL2OpeningLabel({ apiLabelR1 = null, apiLabelR2 = null } = {}) {
  if (apiLabelR1 && apiLabelR2 && apiLabelR1 !== apiLabelR2) {
    return `${apiLabelR1} · ${apiLabelR2}`
  }
  if (apiLabelR1) {
    return apiLabelR1
  }
  if (apiLabelR2) {
    return apiLabelR2
  }
  return 'Losers Rounds 1–2'
}

/**
 * Tree layout with L2 R1+R2 stacked in the first visual column (SIM-428 Option C).
 * Interleaves same matchIndex pairs (R1-Mi then R2-Mi) so R3 merge forks stay adjacent.
 */
export function layoutBracketTreeCollapsedL2Opening(
  series = [],
  { matchHeight = 56, columnWidth = 220, roundGap = 56, nodeGap = 16 } = {},
) {
  if (!series.length) {
    return {
      rounds: [],
      width: 0,
      height: 0,
      matchHeight,
      columnWidth,
      roundGap,
      nodeGap,
      tree: 'L2',
      layoutMode: 'tree',
      collapsedL2Opening: true,
    }
  }

  const byRound = groupBy(series, (item) => item.round)
  const laterRounds = Object.keys(byRound)
    .map(Number)
    .filter((round) => round >= 3)
    .sort((left, right) => left - right)

  const r1 = [...(byRound[1] || [])].sort((left, right) => left.matchIndex - right.matchIndex)
  const r2 = [...(byRound[2] || [])].sort((left, right) => left.matchIndex - right.matchIndex)
  const maxPair = Math.max(r1.length, r2.length, 1)
  const r1ByIndex = new Map(r1.map((entry) => [entry.matchIndex, entry]))
  const r2ByIndex = new Map(r2.map((entry) => [entry.matchIndex, entry]))

  const openingNodes = []
  let cursor = 0
  for (let matchIndex = 1; matchIndex <= maxPair; matchIndex += 1) {
    const first = r1ByIndex.get(matchIndex)
    const second = r2ByIndex.get(matchIndex)
    if (first) {
      openingNodes.push({ ...first, top: cursor })
      cursor += matchHeight + nodeGap
    }
    if (second) {
      openingNodes.push({ ...second, top: cursor })
      cursor += matchHeight + nodeGap
    }
  }
  const nodeByKey = new Map()
  openingNodes.forEach((node) => {
    nodeByKey.set(`${node.round}-${node.matchIndex}`, node)
  })

  const rounds = [
    {
      round: 1,
      collapsedRounds: [1, 2],
      nodes: openingNodes,
    },
  ]

  laterRounds.forEach((roundNumber, laterIndex) => {
    const roundSeries = [...byRound[roundNumber]].sort(
      (left, right) => left.matchIndex - right.matchIndex,
    )
    const prevRound = rounds[rounds.length - 1]
    const prevCount =
      laterIndex === 0
        ? Math.max(r1.length, r2.length, 1)
        : prevRound.nodes.length
    const nextCount = roundSeries.length

    const nodes = roundSeries.map((entry) => {
      let top
      if (laterIndex === 0 && shouldCollapseL2OpeningRounds(series)) {
        // Opening merge: R3-Mi centers between R1-Mi and R2-Mi.
        const feeders = [1, 2]
          .map((round) => nodeByKey.get(`${round}-${entry.matchIndex}`))
          .filter(Boolean)
        if (feeders.length) {
          const firstTop = Math.min(...feeders.map((node) => node.top))
          const lastTop = Math.max(...feeders.map((node) => node.top))
          top = (firstTop + lastTop) / 2
        } else {
          top = (entry.matchIndex - 1) * matchHeight
        }
      } else if (nextCount === prevCount) {
        const feeder = nodeByKey.get(`${prevRound.round}-${entry.matchIndex}`)
        top = feeder ? feeder.top : (entry.matchIndex - 1) * matchHeight
      } else if (prevCount > nextCount && prevCount % nextCount === 0) {
        const feeders = feederMatchIndexes(entry.matchIndex, prevCount, nextCount)
          .map((matchIndex) => nodeByKey.get(`${prevRound.round}-${matchIndex}`))
          .filter(Boolean)
        if (feeders.length) {
          const firstTop = Math.min(...feeders.map((node) => node.top))
          const lastTop = Math.max(...feeders.map((node) => node.top))
          top = (firstTop + lastTop) / 2
        } else {
          top = (entry.matchIndex - 1) * matchHeight
        }
      } else {
        const prevTops = prevRound.nodes.map((node) => node.top)
        const spanTop = Math.min(...prevTops)
        const spanBottom = Math.max(...prevTops)
        const t = nextCount === 1 ? 0.5 : (entry.matchIndex - 1) / (nextCount - 1)
        top = spanTop + t * (spanBottom - spanTop)
      }

      const node = { ...entry, top }
      nodeByKey.set(`${roundNumber}-${entry.matchIndex}`, node)
      return node
    })

    rounds.push({ round: roundNumber, nodes })
  })

  const height = Math.max(
    matchHeight,
    ...rounds.flatMap(({ nodes }) => nodes.map((node) => node.top + matchHeight)),
  )
  const width = rounds.length * columnWidth + Math.max(rounds.length - 1, 0) * roundGap

  return {
    rounds,
    width,
    height,
    matchHeight,
    columnWidth,
    roundGap,
    nodeGap,
    round1Count: openingNodes.length,
    tree: 'L2',
    layoutMode: 'tree',
    collapsedL2Opening: true,
  }
}

/**
 * Prefer tree layout; fall back to columns when the tree is not feasible (SIM-352).
 * L2 opening R1+R2 collapse (SIM-428 Option C) wins when applicable.
 */
export function layoutBracketPreferred(series = [], options = {}) {
  if (shouldCollapseL2OpeningRounds(series)) {
    return layoutBracketTreeCollapsedL2Opening(series, options)
  }
  const treeLayout = layoutBracketTree(series, options)
  if (treeLayoutIsFeasible(treeLayout)) {
    return treeLayout
  }
  return {
    ...layoutBracketColumns(series, options),
    fellBackFromTree: true,
  }
}

/**
 * SVG path strings connecting bracket match nodes.
 * Supports 1:1 drop-in lines and N:1 consolidation forks (adjacent feeders).
 * Collapsed L2 openings fork R1-Mi + R2-Mi into R3-Mi (SIM-428 Option C).
 */
export function bracketConnectorPaths(layout) {
  const paths = []
  const { rounds, matchHeight, columnWidth, roundGap } = layout
  if (rounds.length < 2) {
    return paths
  }

  const slotByKey = new Map()
  rounds.forEach(({ round, nodes, collapsedRounds }) => {
    nodes.forEach((node) => {
      // Collapsed opening keeps original node.round (1 or 2); also index by match for forks.
      slotByKey.set(`${node.round ?? round}-${node.matchIndex}`, node)
      if (!collapsedRounds) {
        slotByKey.set(`${round}-${node.matchIndex}`, node)
      }
    })
  })

  for (let roundIndex = 1; roundIndex < rounds.length; roundIndex += 1) {
    const prevRound = rounds[roundIndex - 1]
    const nextRound = rounds[roundIndex]
    const prevCount = prevRound.nodes.length
    const nextCount = nextRound.nodes.length
    const xStart = (roundIndex - 1) * (columnWidth + roundGap) + columnWidth
    const xMid = xStart + roundGap / 2
    const xEnd = roundIndex * (columnWidth + roundGap)

    const useCollapsedOpeningFork = roundIndex === 1 && layout.collapsedL2Opening

    nextRound.nodes.forEach((parent) => {
      let centers
      if (useCollapsedOpeningFork) {
        centers = [1, 2]
          .map((round) => slotByKey.get(`${round}-${parent.matchIndex}`))
          .filter(Boolean)
          .map((node) => node.top + matchHeight / 2)
      } else {
        centers = feederMatchIndexes(parent.matchIndex, prevCount, nextCount)
          .map((matchIndex) => slotByKey.get(`${prevRound.round}-${matchIndex}`))
          .filter(Boolean)
          .map((node) => node.top + matchHeight / 2)
      }

      if (!centers.length) {
        return
      }

      const parentCenter = parent.top + matchHeight / 2
      if (centers.length === 1) {
        const childCenter = centers[0]
        if (Math.abs(childCenter - parentCenter) < 0.5) {
          paths.push(`M ${xStart} ${childCenter} H ${xEnd}`)
        } else {
          paths.push(`M ${xStart} ${childCenter} H ${xMid} V ${parentCenter} H ${xEnd}`)
        }
        return
      }

      const topCenter = Math.min(...centers)
      const bottomCenter = Math.max(...centers)
      paths.push(
        `M ${xStart} ${topCenter} H ${xMid} V ${bottomCenter} H ${xStart} M ${xMid} ${parentCenter} H ${xEnd}`,
      )
    })
  }

  return paths
}
