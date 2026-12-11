import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { buildPlayerCreatePayload, formFromPlayerClone, validatePlayerCreateForm } from './playerCreate.js'

describe('player create form', () => {
  it('prefills create fields from a cloned player', () => {
    assert.deepEqual(formFromPlayerClone({ name: 'Ada', position: 'SS', team_id: 12, age: 24 }), {
      name: 'Ada',
      position: 'SS',
      team_id: '12',
      age: '24',
    })
  })

  it('sends name, position, team, and age, with an empty team as null', () => {
    assert.deepEqual(
      buildPlayerCreatePayload({ name: '  Ada ', position: 'SS', team_id: '', age: '24' }),
      { name: 'Ada', position: 'SS', team_id: null, age: 24 },
    )
    assert.equal(buildPlayerCreatePayload({ name: 'Ada', position: 'SS', team_id: '12', age: '24' }).team_id, 12)
  })

  it('rejects a missing position and an age outside 15–60', () => {
    assert.match(validatePlayerCreateForm({ name: 'Ada', position: '', team_id: '', age: '24' }), /Position/)
    assert.match(validatePlayerCreateForm({ name: 'Ada', position: 'SS', team_id: '', age: '10' }), /Age/)
    assert.equal(validatePlayerCreateForm({ name: 'Ada', position: 'SS', team_id: '', age: '24' }), null)
  })
})
