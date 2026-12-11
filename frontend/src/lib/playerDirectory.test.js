import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { applyPlayerDirectoryFilters, playerListPath } from './playerDirectory.js'

const rows = [
  { id: 1, name: 'Pro', player_status: 'pro', nation_id: 4, position: 'SS', age: 28, is_active: true },
  { id: 2, name: 'Kid', player_status: 'amateur', nation_id: 4, position: 'CF', age: 16, is_active: true },
  { id: 3, name: 'Free', player_status: 'free_agent', nation_id: 9, position: 'SP', age: 30, is_active: true },
  { id: 4, name: 'Old', player_status: 'retired', nation_id: 4, position: '1B', age: 41, is_active: false, retired_season: 2000 },
]

describe('playerListPath', () => {
  it('sends amateurs and free agents to their directories', () => {
    assert.match(playerListPath({ status: 'amateur', nationId: '4', position: 'CF', minAge: '16', maxAge: '16' }), /\/api\/players\/amateurs/)
    assert.match(playerListPath({ status: 'free_agent', nationId: '', position: 'SP', minAge: '', maxAge: '' }), /\/api\/players\/free-agents/)
    assert.match(playerListPath({ status: 'pro', nationId: '', position: '', minAge: '', maxAge: '' }), /\/api\/players\?/)
  })
})

describe('applyPlayerDirectoryFilters', () => {
  it('filters status, nation, position, age, Hall of Fame, and retired number', () => {
    const honors = { hofIds: new Set([4]), retiredIds: new Set([4]) }
    const pros = applyPlayerDirectoryFilters(rows, {
      status: 'pro', nationId: '4', position: 'SS', minAge: '20', maxAge: '35', hof: '', retiredNumber: '',
    }, honors)
    assert.deepEqual(pros.map((row) => row.id), [1])

    const kids = applyPlayerDirectoryFilters(rows, {
      status: 'amateur', nationId: '', position: '', minAge: '15', maxAge: '18', hof: 'no', retiredNumber: 'no',
    }, honors)
    assert.deepEqual(kids.map((row) => row.id), [2])

    const honored = applyPlayerDirectoryFilters(rows, {
      status: 'retired', nationId: '', position: '', minAge: '', maxAge: '', hof: 'yes', retiredNumber: 'yes',
    }, honors)
    assert.deepEqual(honored.map((row) => row.id), [4])
  })
})
