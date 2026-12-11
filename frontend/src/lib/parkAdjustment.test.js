/*
 * FILE GUIDE — parkAdjustment.test.js
 * What this is: Client park-scalar checks for rate stats vs counting stats.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { withParkAdjustedStats } from './parkAdjustment.js'

describe('withParkAdjustedStats', () => {
  it('divides rate stats and leaves counting stats raw', () => {
    const row = withParkAdjustedStats(
      { ops: 1, hr: 40, hits: 10, era: 4.5, ops_plus: 120, era_plus: 80, park_scalar: 1.25 },
      true,
    )
    assert.equal(row.hr, 40)
    assert.equal(row.hits, 10)
    assert.equal(row.ops, 0.8)
    assert.equal(row.era, 3.6)
    assert.equal(row.ops_plus, 96)
    assert.equal(row.era_plus, 100)
  })

  it('leaves a neutral scalar unchanged', () => {
    const source = { ops: 0.8, hr: 3, park_scalar: 1 }
    assert.equal(withParkAdjustedStats(source, true), source)
    assert.equal(withParkAdjustedStats({ ops: 0.8, hr: 3, park_scalar: 1.2 }, false).ops, 0.8)
  })
})
