import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  AUTHORING_LEAGUE_DRAFT_KEY,
  clearStorageKey,
  readStorageKey,
  writeStorageKey,
} from './storageKeys.js'

function fakeStorage(initial = {}) {
  const map = new Map(Object.entries(initial))
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => {
      map.set(key, String(value))
    },
    removeItem: (key) => {
      map.delete(key)
    },
    _map: map,
  }
}

describe('storageKeys dual-read (SIM-491)', () => {
  it('reads primary key when present', () => {
    const store = fakeStorage({
      [AUTHORING_LEAGUE_DRAFT_KEY.primary]: '{"name":"new"}',
      [AUTHORING_LEAGUE_DRAFT_KEY.legacy]: '{"name":"old"}',
    })
    assert.equal(readStorageKey(AUTHORING_LEAGUE_DRAFT_KEY, store), '{"name":"new"}')
  })

  it('falls back to legacy and migrates to primary', () => {
    const store = fakeStorage({
      [AUTHORING_LEAGUE_DRAFT_KEY.legacy]: '{"name":"legacy"}',
    })
    assert.equal(readStorageKey(AUTHORING_LEAGUE_DRAFT_KEY, store), '{"name":"legacy"}')
    assert.equal(store.getItem(AUTHORING_LEAGUE_DRAFT_KEY.primary), '{"name":"legacy"}')
  })

  it('writes primary and clears legacy', () => {
    const store = fakeStorage({
      [AUTHORING_LEAGUE_DRAFT_KEY.legacy]: 'old',
    })
    assert.equal(writeStorageKey(AUTHORING_LEAGUE_DRAFT_KEY, 'fresh', store), true)
    assert.equal(store.getItem(AUTHORING_LEAGUE_DRAFT_KEY.primary), 'fresh')
    assert.equal(store.getItem(AUTHORING_LEAGUE_DRAFT_KEY.legacy), null)
  })

  it('clears both keys', () => {
    const store = fakeStorage({
      [AUTHORING_LEAGUE_DRAFT_KEY.primary]: 'a',
      [AUTHORING_LEAGUE_DRAFT_KEY.legacy]: 'b',
    })
    clearStorageKey(AUTHORING_LEAGUE_DRAFT_KEY, store)
    assert.equal(store.getItem(AUTHORING_LEAGUE_DRAFT_KEY.primary), null)
    assert.equal(store.getItem(AUTHORING_LEAGUE_DRAFT_KEY.legacy), null)
  })
})
