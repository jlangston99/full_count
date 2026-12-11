/*
 * FILE GUIDE — raceBoard.test.js
 * What this is: Unit tests for Swiss Pool Race record buckets (SIM-300).
 * What the user sees: N/A — CLI tests for column order and green/red thresholds.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  buildRaceBoard,
  raceBucketTone,
  raceColumnHeading,
  readRaceThresholds,
  summarizeRaceBoard,
} from './raceBoard.js'

/** Locked 4/4 occupied-bucket order after each round. */
const FOUR_FOUR_ROUNDS = [
  ['0-0'],
  ['1-0', '0-1'],
  ['2-0', '1-1', '0-2'],
  ['3-0', '2-1', '1-2', '0-3'],
  ['4-0', '3-1', '2-2', '1-3', '0-4'],
  ['4-0', '4-1', '3-2', '2-3', '1-4', '0-4'],
  ['4-0', '4-1', '4-2', '3-3', '2-4', '1-4', '0-4'],
  ['4-0', '4-1', '4-2', '4-3', '3-4', '2-4', '1-4', '0-4'],
]

function rowsFromLabels(labels) {
  return labels.map((label, index) => {
    const [wins, losses] = label.split('-').map(Number)
    return {
      wins,
      losses,
      team: { id: index + 1, name: `Club ${label}` },
      entry: { seed: index + 1 },
    }
  })
}

describe('readRaceThresholds', () => {
  it('defaults to 4/4', () => {
    assert.deepEqual(readRaceThresholds(undefined), { winsToAdvance: 4, lossesToEliminate: 4 })
    assert.deepEqual(readRaceThresholds({}), { winsToAdvance: 4, lossesToEliminate: 4 })
  })

  it('reads authorable W/L', () => {
    assert.deepEqual(readRaceThresholds({ wins_to_advance: 3, losses_to_eliminate: '2' }), {
      winsToAdvance: 3,
      lossesToEliminate: 2,
    })
  })
})

describe('4/4 round snapshots', () => {
  for (const [round, labels] of FOUR_FOUR_ROUNDS.entries()) {
    it(`round ${round} keeps occupied buckets in win% order`, () => {
      const shuffled = [...labels].reverse()
      const board = buildRaceBoard(rowsFromLabels(shuffled), {
        winsToAdvance: 4,
        lossesToEliminate: 4,
      })
      assert.deepEqual(
        board.map((bucket) => bucket.label),
        labels,
      )
      for (const bucket of board) {
        const [wins, losses] = bucket.label.split('-').map(Number)
        assert.equal(bucket.tone, raceBucketTone(wins, losses, 4, 4))
      }
    })
  }

  it('ends the final line on 0-4', () => {
    const finalLine = FOUR_FOUR_ROUNDS.at(-1)
    assert.equal(finalLine.at(-1), '0-4')
  })

  it('paints win-threshold columns green and loss-threshold columns red', () => {
    const board = buildRaceBoard(rowsFromLabels(FOUR_FOUR_ROUNDS.at(-1)), {
      winsToAdvance: 4,
      lossesToEliminate: 4,
    })
    const tones = Object.fromEntries(board.map((bucket) => [bucket.label, bucket.tone]))
    assert.equal(tones['4-0'], 'qualified')
    assert.equal(tones['4-1'], 'qualified')
    assert.equal(tones['4-3'], 'qualified')
    assert.equal(tones['3-4'], 'eliminated')
    assert.equal(tones['0-4'], 'eliminated')
    assert.equal(summarizeRaceBoard(board).stillIn, 0)
  })

  it('leaves mid-race records uncolored', () => {
    const board = buildRaceBoard(rowsFromLabels(['4-0', '2-2', '0-4']), {
      winsToAdvance: 4,
      lossesToEliminate: 4,
    })
    const tones = Object.fromEntries(board.map((bucket) => [bucket.label, bucket.tone]))
    assert.equal(tones['4-0'], 'qualified')
    assert.equal(tones['2-2'], 'still-in')
    assert.equal(tones['0-4'], 'eliminated')
    assert.deepEqual(summarizeRaceBoard(board), { qualified: 1, stillIn: 1, eliminated: 1 })
  })
})

describe('bucket sort and color', () => {
  it('hides empty buckets', () => {
    const board = buildRaceBoard(rowsFromLabels(['4-0', '0-4']), {
      winsToAdvance: 4,
      lossesToEliminate: 4,
    })
    assert.deepEqual(
      board.map((bucket) => bucket.label),
      ['4-0', '0-4'],
    )
  })

  it('places the 0-0 start ahead of played records', () => {
    const board = buildRaceBoard(rowsFromLabels(['1-0', '0-1', '0-0']), {
      winsToAdvance: 4,
      lossesToEliminate: 4,
    })
    assert.deepEqual(
      board.map((bucket) => bucket.label),
      ['0-0', '1-0', '0-1'],
    )
    assert.equal(board[0].tone, 'still-in')
  })

  it('breaks a shared win% toward more wins, then fewer losses', () => {
    const board = buildRaceBoard(rowsFromLabels(['2-2', '1-1', '3-3']), {
      winsToAdvance: 4,
      lossesToEliminate: 4,
    })
    assert.deepEqual(
      board.map((bucket) => bucket.label),
      ['3-3', '2-2', '1-1'],
    )
  })

  it('orders a 3/2 race and colors both thresholds', () => {
    const labels = ['0-2', '1-2', '0-1', '1-1', '2-1', '3-1', '1-0', '2-0', '3-0', '0-0']
    const board = buildRaceBoard(rowsFromLabels(labels), {
      winsToAdvance: 3,
      lossesToEliminate: 2,
    })
    assert.deepEqual(
      board.map((bucket) => bucket.label),
      ['0-0', '3-0', '2-0', '1-0', '3-1', '2-1', '1-1', '1-2', '0-1', '0-2'],
    )
    const tones = Object.fromEntries(board.map((bucket) => [bucket.label, bucket.tone]))
    assert.equal(tones['3-0'], 'qualified')
    assert.equal(tones['3-1'], 'qualified')
    assert.equal(tones['2-1'], 'still-in')
    assert.equal(tones['0-1'], 'still-in')
    assert.equal(tones['1-2'], 'eliminated')
    assert.equal(tones['0-2'], 'eliminated')
  })

  it('prefers green when a record has already reached the win line', () => {
    assert.equal(raceBucketTone(3, 2, 3, 2), 'qualified')
  })

  it('sorts inside a bucket by seed, then name', () => {
    const board = buildRaceBoard(
      [
        { wins: 1, losses: 1, team: { id: 1, name: 'Zeta' }, entry: { seed: 3 } },
        { wins: 1, losses: 1, team: { id: 2, name: 'Alpha' }, entry: { seed: 3 } },
        { wins: 1, losses: 1, team: { id: 3, name: 'Mid' }, entry: { seed: 1 } },
      ],
      { preferEntrySeed: true },
    )
    assert.deepEqual(
      board[0].teams.map((row) => row.team.name),
      ['Mid', 'Alpha', 'Zeta'],
    )
    assert.equal(raceColumnHeading(board[0]), '1-1 · 3 teams')
  })

  it('sorts a national bucket by Elo rank, then name', () => {
    const board = buildRaceBoard(
      [
        { wins: 2, losses: 0, team: { name: 'Beta' }, entry: { seed: 1, elo_rank: 8 } },
        { wins: 2, losses: 0, team: { name: 'Alpha' }, entry: { seed: 9, elo_rank: 2 } },
      ],
      { preferEntrySeed: false },
    )
    assert.deepEqual(
      board[0].teams.map((row) => row.team.name),
      ['Alpha', 'Beta'],
    )
  })

  it('keeps a 128-team column as one occupied bucket', () => {
    const rows = Array.from({ length: 128 }, (_, index) => ({
      wins: 1,
      losses: 1,
      team: { id: index + 1, name: `Club ${String(index + 1).padStart(3, '0')}` },
      entry: { seed: index + 1 },
    }))
    const board = buildRaceBoard(rows, { winsToAdvance: 4, lossesToEliminate: 4 })
    assert.equal(board.length, 1)
    assert.equal(board[0].teams.length, 128)
    assert.equal(board[0].tone, 'still-in')
    assert.equal(board[0].teams[0].entry.seed, 1)
    assert.equal(board[0].teams.at(-1).entry.seed, 128)
  })
})
