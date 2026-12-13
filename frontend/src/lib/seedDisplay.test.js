/*
 * FILE GUIDE — seedDisplay.test.js
 * What this is: Unit tests for pool-finish seed badges and bracket seeding captions.
 * What the user sees: N/A — CLI tests.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  bracketSeedingCaption,
  formatSeedBadge,
  isPoolSeededBracket,
  seedByTeamIdFromEntries,
  seedLabelByTeamIdFromEntries,
} from './seedDisplay.js'

const entries = [
  { team: { id: 7 }, seed: 1, seed_label: 'A1', elo_rank: 4 },
  { team: { id: 8 }, seed: 4, seed_label: 'B2', elo_rank: 1 },
]

describe('seedDisplay', () => {
  it('keeps numeric seeds for bracket order and exposes pool labels separately', () => {
    assert.deepEqual(seedByTeamIdFromEntries(entries, true), { 7: 1, 8: 4 })
    assert.deepEqual(seedLabelByTeamIdFromEntries(entries), { 7: 'A1', 8: 'B2' })
  })

  it('prints pool labels without a hash and numeric seeds with a hash', () => {
    assert.equal(formatSeedBadge(1, 'A1'), 'A1')
    assert.equal(formatSeedBadge('A1'), 'A1')
    assert.equal(formatSeedBadge(12), '#12')
    assert.equal(formatSeedBadge(null), null)
  })

  it('names pool placement with the commissioner tokens', () => {
    assert.equal(
      bracketSeedingCaption({ seeding: { initial: 'pool_rank', pool_placement: 'POOL_AVOID' } }),
      'avoid_pool',
    )
    assert.equal(
      bracketSeedingCaption({ seeding: { initial: 'pool_rank', pool_placement: 'SAME_POOL' } }),
      'same_pool',
    )
    assert.equal(
      bracketSeedingCaption({ seeding: { initial: 'interweave', pool_placement: 'POOL_PARTNER' } }),
      'pool_partners',
    )
    assert.equal(bracketSeedingCaption({ seeding: { initial: 'pool_rank' } }), 'pool_partners')
    assert.equal(isPoolSeededBracket({ seeding: { initial: 'pool_rank' } }), true)
  })

  it('shows the actual seeding source when the bracket is not pool-seeded', () => {
    assert.equal(bracketSeedingCaption({ seeding: { initial: 'club_power' } }), 'club_power')
    assert.equal(bracketSeedingCaption({ seeding: { initial: 'league_standing' } }), 'league_standing')
    assert.equal(bracketSeedingCaption({ seeding: { initial: 'national_ranking' } }), 'national_ranking')
    assert.equal(bracketSeedingCaption({ seeding: { initial: 'random' } }), 'random')
    assert.equal(bracketSeedingCaption({ seeding: { initial: 'split_bracket' } }), 'split_bracket')
    assert.equal(
      bracketSeedingCaption({ seeding: { initial: 'preserve_entry_seeds' } }),
      'preserve_entry_seeds',
    )
    assert.equal(bracketSeedingCaption({ seeding: { initial: 'last_round' } }), 'last_round')
    assert.equal(isPoolSeededBracket({ seeding: { initial: 'club_power' } }), false)
    assert.equal(bracketSeedingCaption({}), null)
  })
})
