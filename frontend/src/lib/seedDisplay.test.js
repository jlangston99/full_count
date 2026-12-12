/*
 * FILE GUIDE — seedDisplay.test.js
 * What this is: Unit tests for pool-finish seed badges.
 * What the user sees: N/A — CLI tests.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  formatSeedBadge,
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
})
