/*
 * FILE GUIDE — scoutScale.test.js
 * What this is: 20–80 bar math for player tools.
 * What the user sees: 20 is empty, 50 is halfway, 80 is full.
 * API endpoints: None.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { potentialForTool, scoutBarPct } from './scoutScale.js'

describe('scout 20–80 scale', () => {
  it('puts 20 at 0%, 50 at 50%, and 80 at 100%', () => {
    assert.equal(scoutBarPct(20), 0)
    assert.equal(scoutBarPct(50), 50)
    assert.equal(scoutBarPct(80), 100)
  })

  it('clamps grades outside 20–80 to the bar edges', () => {
    assert.equal(scoutBarPct(10), 0)
    assert.equal(scoutBarPct(90), 100)
    assert.equal(scoutBarPct(null), 0)
  })

  it('uses per-tool potential and overall for the overall bar', () => {
    const pots = { contact: 70, power: 60 }
    assert.equal(potentialForTool('contact', pots, 75), 70)
    assert.equal(potentialForTool('overall', pots, 75), 75)
    assert.equal(potentialForTool('eye', pots, 75), 75)
    assert.equal(potentialForTool('speed', null, null), null)
  })
})
