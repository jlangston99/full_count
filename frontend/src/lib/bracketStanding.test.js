/*
 * FILE GUIDE — bracketStanding.test.js
 * What this is: Unit tests for classic SE / multi-elim entrant badges (SIM-403 / SIM-427).
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { bracketStanding } from './bracketStanding.js'

describe('bracketStanding classic single_elim (SIM-403)', () => {
  it('reserves CHAMPION for champion and ALIVE for mid-series survivors', () => {
    assert.equal(bracketStanding({ status: 'champion' }, 'single_elim', 'complete'), 'CHAMPION')
    assert.equal(bracketStanding({ status: 'active' }, 'single_elim', 'in_progress'), 'ALIVE')
    assert.equal(bracketStanding({ status: 'eliminated' }, 'single_elim', 'in_progress'), 'ELIMINATED')
  })

  it('does not treat mid-series active as WINNERS/CHAMPION', () => {
    assert.notEqual(bracketStanding({ status: 'active' }, 'single_elim', 'in_progress'), 'WINNERS')
    assert.notEqual(bracketStanding({ status: 'active' }, 'single_elim', 'in_progress'), 'CHAMPION')
  })
})

describe('bracketStanding multi-elim unchanged (SIM-403)', () => {
  it('keeps WINNERS for alive double-elim entries', () => {
    assert.equal(
      bracketStanding({ status: 'active', bracket_losses: 0 }, 'double_elim', 'in_progress'),
      'WINNERS',
    )
    assert.equal(bracketStanding({ status: 'champion' }, 'double_elim', 'complete'), 'WINNERS')
  })
})

describe('bracketStanding triple_elim tiers (SIM-427)', () => {
  it('maps losses to WINNERS / MIDDLE / LOSERS / ELIMINATED', () => {
    assert.equal(
      bracketStanding({ status: 'active', bracket_losses: 0 }, 'triple_elim', 'in_progress'),
      'WINNERS',
    )
    assert.equal(
      bracketStanding({ status: 'active', bracket_losses: 1 }, 'triple_elim', 'in_progress'),
      'MIDDLE',
    )
    assert.equal(
      bracketStanding({ status: 'active', bracket_losses: 2 }, 'triple_elim', 'in_progress'),
      'LOSERS',
    )
    assert.equal(
      bracketStanding({ status: 'active', bracket_losses: 3 }, 'triple_elim', 'in_progress'),
      'ELIMINATED',
    )
  })

  it('never returns BOTTOM or LOSERS for 1-loss TE', () => {
    assert.notEqual(
      bracketStanding({ status: 'active', bracket_losses: 1 }, 'triple_elim', 'in_progress'),
      'LOSERS',
    )
    assert.notEqual(
      bracketStanding({ status: 'active', bracket_losses: 2 }, 'triple_elim', 'in_progress'),
      'BOTTOM',
    )
  })

  it('keeps TE tiers after stage complete', () => {
    assert.equal(
      bracketStanding({ status: 'active', bracket_losses: 1 }, 'triple_elim', 'complete'),
      'MIDDLE',
    )
    assert.equal(
      bracketStanding({ status: 'active', bracket_losses: 2 }, 'triple_elim', 'complete'),
      'LOSERS',
    )
  })
})

describe('bracketStanding double_elim tiers (SIM-427)', () => {
  it('labels 1-loss as LOSERS (not MIDDLE) and eliminates at 2', () => {
    assert.equal(
      bracketStanding({ status: 'active', bracket_losses: 1 }, 'double_elim', 'in_progress'),
      'LOSERS',
    )
    assert.notEqual(
      bracketStanding({ status: 'active', bracket_losses: 1 }, 'double_elim', 'in_progress'),
      'MIDDLE',
    )
    assert.equal(
      bracketStanding({ status: 'active', bracket_losses: 2 }, 'double_elim', 'in_progress'),
      'ELIMINATED',
    )
  })
})
