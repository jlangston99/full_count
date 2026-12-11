/*
 * FILE GUIDE — tournamentHostSites.test.js
 * What this is: Unit tests for multi-host site row serialization (SIM-243).
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  EMPTY_HOST_SITE,
  defaultHostRecurrence,
  normalizeHostSites,
  serializeHostSites,
} from './tournamentHostSites.js'

describe('tournamentHostSites', () => {
  it('serializeHostSites drops blank draft rows but keeps filled sites', () => {
    const draftRows = [
      { nation_id: '12', ballpark_id: '34' },
      { ...EMPTY_HOST_SITE },
    ]
    assert.deepEqual(serializeHostSites(draftRows), [
      { nation_id: 12, ballpark_id: 34 },
    ])
  })

  it('adding an empty row keeps draft UI rows without changing persisted payload', () => {
    const persisted = []
    const rowsAfterAdd = [...normalizeHostSites(persisted), { ...EMPTY_HOST_SITE }]
    assert.equal(rowsAfterAdd.length, 1)
    assert.deepEqual(serializeHostSites(rowsAfterAdd), [])
    assert.deepEqual(serializeHostSites(persisted), [])
  })

  it('normalizeHostSites maps API host_sites into form rows', () => {
    assert.deepEqual(
      normalizeHostSites([
        { nation_id: 5, ballpark_id: null },
        { nation_id: null, ballpark_id: 9 },
      ]),
      [
        { nation_id: '5', ballpark_id: '', stage_scope: '', stage_number: '' },
        { nation_id: '', ballpark_id: '9', stage_scope: '', stage_number: '' },
      ],
    )
  })

  it('serializeHostSites keeps a stage tag and all-stages scope', () => {
    assert.deepEqual(
      serializeHostSites([
        { nation_id: '1', ballpark_id: '2', stage_scope: 'stage', stage_number: '1' },
        { nation_id: '3', ballpark_id: '', stage_scope: 'all', stage_number: '' },
        { nation_id: '4', ballpark_id: '', stage_scope: '', stage_number: '' },
      ]),
      [
        { nation_id: 1, ballpark_id: 2, stage_number: 1, stage_scope: 'stage' },
        { nation_id: 3, ballpark_id: undefined, stage_scope: 'all' },
        { nation_id: 4, ballpark_id: undefined },
      ],
    )
  })

  it('defaultHostRecurrence advances WC and WBC only', () => {
    assert.equal(defaultHostRecurrence('WC'), 'advance')
    assert.equal(defaultHostRecurrence('wbc'), 'advance')
    assert.equal(defaultHostRecurrence('EURO'), 'clear')
    assert.equal(defaultHostRecurrence(''), 'clear')
  })
})
