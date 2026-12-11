/*
 * FILE GUIDE — standingsTiebreakers.test.js
 * What this is: Unit tests for standings tiebreaker footer notes.
 * What the user sees: N/A — CLI tests for who / rule / result copy.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  POOL_DEFAULT_TIEBREAKER_LADDER,
  buildGroupRankPrizes,
  buildLeagueRankPrizes,
  explainStandingsTiebreakers,
  poolTiebreakerLadder,
} from './standingsTiebreakers.js'

function club(id, abbreviation, wins, losses, extra = {}) {
  return { id, abbreviation, wins, losses, ...extra }
}

function tbGame(homeId, awayId, homeScore, awayScore, abbrs = {}) {
  return {
    game_type: 'tiebreaker',
    status: 'final',
    home_score: homeScore,
    away_score: awayScore,
    home_team: { id: homeId, abbreviation: abbrs.home || `T${homeId}` },
    away_team: { id: awayId, abbreviation: abbrs.away || `T${awayId}` },
  }
}

describe('poolTiebreakerLadder', () => {
  it('matches backend Default preset when stage omits tiebreakers', () => {
    assert.deepEqual(poolTiebreakerLadder(undefined), ['mini_table', 'h2h', 'game'])
    assert.deepEqual(poolTiebreakerLadder(null), POOL_DEFAULT_TIEBREAKER_LADDER)
    assert.deepEqual(poolTiebreakerLadder([]), POOL_DEFAULT_TIEBREAKER_LADDER)
  })

  it('keeps an authored ladder when present', () => {
    assert.deepEqual(poolTiebreakerLadder(['h2h', 'run_diff', 'game']), ['h2h', 'run_diff', 'game'])
  })
})

describe('explainStandingsTiebreakers', () => {
  it('skips clubs that have not played yet', () => {
    const notes = explainStandingsTiebreakers([
      club(1, 'ARA', 0, 0),
      club(2, 'BARQ', 0, 0),
    ])
    assert.deepEqual(notes, [])
  })

    it('reports a two-club head-to-head split', () => {
    const notes = explainStandingsTiebreakers([
      club(1, 'BARQ', 1, 1, { h2h: { 2: { wins: 1, losses: 0 } }, run_diff: 1 }),
      club(2, 'ARA', 1, 1, { h2h: { 1: { wins: 0, losses: 1 } }, run_diff: -1 }),
    ])
    assert.equal(notes.length, 1)
    assert.equal(notes[0].criterion_label, 'Head-to-head')
    assert.deepEqual(notes[0].involved.map((row) => row.abbreviation), ['BARQ', 'ARA'])
    assert.equal(notes[0].result, 'BARQ wins 1-0')
  })

  it('shows a 2-0 series score instead of a generic H2H win', () => {
    const notes = explainStandingsTiebreakers(
      [
        club(1, 'SFS', 7, 7, { h2h: { 2: { wins: 2, losses: 0 } }, run_diff: 2 }),
        club(2, 'BARQ', 7, 7, { h2h: { 1: { wins: 0, losses: 2 } }, run_diff: 6 }),
      ],
      ['h2h', 'mini_table'],
    )
    assert.equal(notes.length, 1)
    assert.equal(notes[0].criterion_label, 'Head-to-head')
    assert.equal(notes[0].result, 'SFS wins 2-0')
  })

  it('does not crown a 1-1 GAC series; notes a deciding game', () => {
    const notes = explainStandingsTiebreakers(
      [
        club(1, 'SFS', 7, 7, { h2h: { 2: { wins: 1, losses: 1 } }, run_diff: 2 }),
        club(2, 'BARQ', 7, 7, { h2h: { 1: { wins: 1, losses: 1 } }, run_diff: 6 }),
      ],
      ['h2h', 'mini_table'],
    )
    assert.equal(notes.length, 1)
    assert.equal(notes[0].criterion, 'game')
    assert.equal(notes[0].result, '1-1, deciding game')
  })

  it('skips notes when both leftover clubs already have the same next-stage spot', () => {
    const rankPrizes = buildGroupRankPrizes({
      groupSize: 8,
      advancementRules: [{ qualifier_type: 'top_n', spots: 4, to_stage: 2 }],
    })
    const notes = explainStandingsTiebreakers(
      [
        club(1, 'SFS', 10, 4, { standing: 1, h2h: { 2: { wins: 1, losses: 1 } }, run_diff: 2 }),
        club(2, 'BARQ', 10, 4, { standing: 2, h2h: { 1: { wins: 1, losses: 1 } }, run_diff: 6 }),
      ],
      ['h2h', 'mini_table'],
      { rankPrizes },
    )
    assert.deepEqual(notes, [])
  })

  it('skips notes when a league W-L tie cannot change a playoff or zone spot', () => {
    const rows = [
      club(1, 'AAA', 8, 8, {
        standing: 5,
        advancement_markers: [],
        qualifications: [],
        h2h: { 2: { wins: 2, losses: 0 } },
        run_diff: 4,
      }),
      club(2, 'BBB', 8, 8, {
        standing: 6,
        advancement_markers: [],
        qualifications: [],
        h2h: { 1: { wins: 0, losses: 2 } },
        run_diff: -4,
      }),
    ]
    const notes = explainStandingsTiebreakers(rows, undefined, {
      rankPrizes: buildLeagueRankPrizes(rows),
    })
    assert.deepEqual(notes, [])
  })

  it('notes a league knot that straddles a playoff marker', () => {
    const rows = [
      club(1, 'AAA', 9, 7, {
        standing: 4,
        advancement_markers: ['v'],
        qualifications: [{ rule_id: 10, rule_type: 'playoff' }],
        h2h: { 2: { wins: 2, losses: 0 } },
        run_diff: 4,
      }),
      club(2, 'BBB', 9, 7, {
        standing: 5,
        advancement_markers: [],
        qualifications: [],
        h2h: { 1: { wins: 0, losses: 2 } },
        run_diff: -4,
      }),
    ]
    const notes = explainStandingsTiebreakers(rows, undefined, {
      rankPrizes: buildLeagueRankPrizes(rows),
    })
    assert.equal(notes.length, 1)
    assert.equal(notes[0].criterion_label, 'Head-to-head')
    assert.equal(notes[0].result, 'AAA wins 2-0')
  })

  it('notes a deciding game when a leftover knot straddles the advancement cutoff', () => {
    const rankPrizes = buildGroupRankPrizes({
      groupSize: 8,
      advancementRules: [{ qualifier_type: 'top_n', spots: 4, to_stage: 2 }],
    })
    const notes = explainStandingsTiebreakers(
      [
        club(1, 'SFS', 7, 7, { standing: 4, h2h: { 2: { wins: 1, losses: 1 } }, run_diff: 2 }),
        club(2, 'BARQ', 7, 7, { standing: 5, h2h: { 1: { wins: 1, losses: 1 } }, run_diff: 6 }),
      ],
      ['h2h', 'mini_table'],
      { rankPrizes },
    )
    assert.equal(notes.length, 1)
    assert.equal(notes[0].criterion, 'game')
    assert.equal(notes[0].result, '1-1, deciding game')
  })

  it('falls through to run differential for leftover clubs', () => {
    const notes = explainStandingsTiebreakers([
      club(1, 'BARQ', 1, 1, {
        h2h: { 2: { wins: 1, losses: 0 }, 3: { wins: 1, losses: 0 } },
        run_diff: 4,
      }),
      club(2, 'ARA', 1, 1, {
        h2h: { 1: { wins: 0, losses: 1 }, 3: { wins: 0, losses: 0 } },
        run_diff: 3,
      }),
      club(3, 'CRBO', 1, 1, {
        h2h: { 1: { wins: 0, losses: 1 }, 2: { wins: 0, losses: 0 } },
        run_diff: -2,
      }),
    ])
    assert.equal(notes.length, 2)
    assert.equal(notes[0].result, 'BARQ wins, ARA & CRBO loss')
    assert.equal(notes[1].criterion_label, 'Run differential')
    assert.equal(notes[1].result, 'ARA wins, CRBO losses')
  })

  it('reports a remaining tie when no rule splits the knot', () => {
    const notes = explainStandingsTiebreakers([
      club(1, 'VAL', 1, 1, { h2h: {}, run_diff: 0, runs_scored: 4, runs_allowed: 4 }),
      club(2, 'CGT', 1, 1, { h2h: {}, run_diff: 0, runs_scored: 4, runs_allowed: 4 }),
    ])
    assert.equal(notes.length, 1)
    assert.equal(notes[0].result, 'tie')
    assert.deepEqual(notes[0].involved.map((row) => row.abbreviation), ['VAL', 'CGT'])
  })

  it('prefers a final TB game over run differential (Group J style)', () => {
    const notes = explainStandingsTiebreakers(
      [
        club(1, 'OSK', 2, 2, {
          standing: 1,
          h2h: { 2: { wins: 0, losses: 0 } },
          run_diff: -3,
        }),
        club(2, 'BRNO', 2, 2, {
          standing: 2,
          h2h: { 1: { wins: 0, losses: 0 } },
          run_diff: 5,
        }),
      ],
      poolTiebreakerLadder(undefined),
      {
        games: [tbGame(1, 2, 4, 2, { home: 'OSK', away: 'BRNO' })],
      },
    )
    assert.equal(notes.length, 1)
    assert.equal(notes[0].criterion, 'game')
    assert.equal(notes[0].criterion_label, 'Tiebreaker game(s)')
    assert.equal(notes[0].result, 'OSK wins 4-2')
    assert.deepEqual(notes[0].involved.map((row) => row.abbreviation), ['OSK', 'BRNO'])
  })

  it('still shows run differential on an authored ladder when no TB game was played', () => {
    const notes = explainStandingsTiebreakers(
      [
        club(1, 'OSK', 2, 2, {
          h2h: { 2: { wins: 0, losses: 0 } },
          run_diff: -3,
        }),
        club(2, 'BRNO', 2, 2, {
          h2h: { 1: { wins: 0, losses: 0 } },
          run_diff: 5,
        }),
      ],
      ['h2h', 'run_diff', 'game'],
    )
    assert.equal(notes.length, 1)
    assert.equal(notes[0].criterion_label, 'Run differential')
    assert.equal(notes[0].result, 'BRNO wins, OSK losses')
  })
})
