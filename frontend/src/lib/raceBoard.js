/*
 * FILE GUIDE — raceBoard.js
 * What this is: Swiss Pool Race board math — occupied W-L buckets, win% order, green/red.
 * What the user sees: Column order and qualified / still-in / eliminated color on the race board.
 * API endpoints: None; reads standings rows already on the stage payload
 */
import { teamName } from './format.js'

/**
 * Positive integer threshold, or the authoring default when the config is missing.
 */
function positiveInt(value, fallback) {
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < 1) {
    return fallback
  }
  return Math.trunc(parsed)
}

/**
 * Wins-to-advance and losses-to-eliminate from stage.config. Defaults are 4/4.
 */
export function readRaceThresholds(config = {}) {
  return {
    winsToAdvance: positiveInt(config?.wins_to_advance, 4),
    lossesToEliminate: positiveInt(config?.losses_to_eliminate, 4),
  }
}

/**
 * Column color. A win threshold paints the bucket green even if losses are also high.
 * Teams stop at the first threshold, so both lines are not expected together.
 */
export function raceBucketTone(wins, losses, winsToAdvance, lossesToEliminate) {
  if (wins >= winsToAdvance) {
    return 'qualified'
  }
  if (losses >= lossesToEliminate) {
    return 'eliminated'
  }
  return 'still-in'
}

/**
 * Left-to-right bucket order: 0-0 (no win%) first, then win% descending.
 * Equal win% breaks to more wins, then fewer losses (3-3 before 2-2).
 */
export function compareRaceBuckets(left, right) {
  const leftPlayed = left.wins + left.losses
  const rightPlayed = right.wins + right.losses
  const leftStart = leftPlayed === 0
  const rightStart = rightPlayed === 0
  if (leftStart !== rightStart) {
    return leftStart ? -1 : 1
  }

  if (!leftStart) {
    const leftScore = left.wins * rightPlayed
    const rightScore = right.wins * leftPlayed
    if (leftScore !== rightScore) {
      return rightScore - leftScore
    }
  }

  if (left.wins !== right.wins) {
    return right.wins - left.wins
  }
  if (left.losses !== right.losses) {
    return left.losses - right.losses
  }
  return 0
}

/**
 * Seed for clubs, Elo rank for national teams, then display name.
 */
function rankKey(row, preferEntrySeed) {
  const entry = row.entry || row
  if (preferEntrySeed) {
    return entry.seed ?? entry.elo_rank ?? 999
  }
  return entry.elo_rank ?? entry.seed ?? 999
}

/**
 * Order teams that share a record.
 */
export function compareRaceRows(left, right, preferEntrySeed = true) {
  const leftRank = rankKey(left, preferEntrySeed)
  const rightRank = rankKey(right, preferEntrySeed)
  if (leftRank !== rightRank) {
    return leftRank - rightRank
  }
  return teamName(left.team).localeCompare(teamName(right.team))
}

/**
 * Occupied record columns only, best win% on the left.
 */
export function buildRaceBoard(rows = [], options = {}) {
  const winsToAdvance = options.winsToAdvance ?? 4
  const lossesToEliminate = options.lossesToEliminate ?? 4
  const preferEntrySeed = options.preferEntrySeed ?? true
  const byRecord = new Map()

  rows.forEach((row) => {
    const wins = row.wins ?? 0
    const losses = row.losses ?? 0
    const key = `${wins}-${losses}`
    let bucket = byRecord.get(key)
    if (!bucket) {
      bucket = { key, wins, losses, teams: [] }
      byRecord.set(key, bucket)
    }
    bucket.teams.push(row)
  })

  return [...byRecord.values()]
    .sort(compareRaceBuckets)
    .map((bucket) => ({
      ...bucket,
      label: `${bucket.wins}-${bucket.losses}`,
      tone: raceBucketTone(bucket.wins, bucket.losses, winsToAdvance, lossesToEliminate),
      teams: [...bucket.teams].sort((left, right) => compareRaceRows(left, right, preferEntrySeed)),
    }))
}

/**
 * Team counts for the board header: qualified, still in, eliminated.
 */
export function summarizeRaceBoard(buckets = []) {
  const summary = { qualified: 0, stillIn: 0, eliminated: 0 }
  buckets.forEach((bucket) => {
    const count = bucket.teams?.length ?? 0
    if (bucket.tone === 'qualified') {
      summary.qualified += count
    } else if (bucket.tone === 'eliminated') {
      summary.eliminated += count
    } else {
      summary.stillIn += count
    }
  })
  return summary
}

/**
 * Column header: `W-L · N teams`.
 */
export function raceColumnHeading(bucket) {
  const count = bucket.teams?.length ?? 0
  const noun = count === 1 ? 'team' : 'teams'
  return `${bucket.wins}-${bucket.losses} · ${count} ${noun}`
}
