import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { entityPath } from './entityPath.js'

describe('entityPath', () => {
  it('routes club and national teams to /teams/:id', () => {
    assert.equal(entityPath('team', 7), '/teams/7')
    assert.equal(entityPath('team', 7, { isNational: true }), '/teams/7')
  })

  it('routes nations to /nations/:id', () => {
    assert.equal(entityPath('nation', 7), '/nations/7')
  })

  it('routes player league tournament park', () => {
    assert.equal(entityPath('player', 3), '/players/3')
    assert.equal(entityPath('league', 2), '/leagues/2')
    assert.equal(entityPath('tournament', 9), '/tournaments/9')
    assert.equal(entityPath('park', 4), '/parks/4')
    assert.equal(entityPath('ballpark', 4), '/parks/4')
  })

  it('returns null without id', () => {
    assert.equal(entityPath('team', null), null)
    assert.equal(entityPath('team', ''), null)
    assert.equal(entityPath('unknown', 1), null)
  })
})
