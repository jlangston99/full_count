import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { groupEventsByHalf, hasPlayState } from './gameLogEvents.js'

describe('SIM-445 game log state helpers', () => {
  it('groups consecutive half innings', () => {
    const groups = groupEventsByHalf([
      { id: 1, half: 'top', inning: 1 },
      { id: 2, half: 'top', inning: 1 },
      { id: 3, half: 'bottom', inning: 1 },
    ])
    assert.equal(groups.length, 2)
    assert.equal(groups[0].events.length, 2)
    assert.equal(groups[1].half, 'bottom')
  })

  it('detects scorebug fields', () => {
    assert.equal(hasPlayState({}), false)
    assert.equal(hasPlayState({ outs: 0 }), true)
    assert.equal(hasPlayState({ balls: 2, strikes: 1 }), true)
  })
})