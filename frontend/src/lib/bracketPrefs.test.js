/*
 * FILE GUIDE — bracketPrefs.test.js
 * What this is: Unit tests for the bracket seed visibility preference (SIM-485).
 * What the user sees: N/A — CLI tests.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  BRACKET_SHOW_SEEDS_STORAGE_KEY,
  initialShowBracketSeeds,
  readShowBracketSeeds,
  writeShowBracketSeeds,
} from './bracketPrefs.js'

function fakeStorage(initial = {}) {
  const values = new Map(Object.entries(initial))
  return {
    getItem(key) {
      return values.has(key) ? values.get(key) : null
    },
    setItem(key, value) {
      values.set(key, String(value))
    },
  }
}

describe('bracket seed visibility preference (SIM-485)', () => {
  it('defaults to visible when nothing is stored', () => {
    assert.equal(readShowBracketSeeds(fakeStorage()), true)
    assert.equal(initialShowBracketSeeds(fakeStorage()), true)
  })

  it('persists hidden and visible choices', () => {
    const storage = fakeStorage()
    assert.equal(writeShowBracketSeeds(false, storage), false)
    assert.equal(storage.getItem(BRACKET_SHOW_SEEDS_STORAGE_KEY), '0')
    assert.equal(readShowBracketSeeds(storage), false)
    assert.equal(writeShowBracketSeeds(true, storage), true)
    assert.equal(storage.getItem(BRACKET_SHOW_SEEDS_STORAGE_KEY), '1')
    assert.equal(readShowBracketSeeds(storage), true)
  })

  it('ignores corrupt values and unavailable storage', () => {
    const storage = fakeStorage({ [BRACKET_SHOW_SEEDS_STORAGE_KEY]: 'maybe' })
    assert.equal(readShowBracketSeeds(storage), true)
    assert.equal(readShowBracketSeeds(null), true)
    assert.equal(writeShowBracketSeeds(false, null), false)
  })
})
