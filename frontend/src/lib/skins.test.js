import assert from 'node:assert/strict'
import { describe, it, beforeEach, afterEach } from 'node:test'

import {
  applySkin,
  cycleSkin,
  DEFAULT_SKIN_ID,
  LEGACY_THEME_STORAGE_KEY,
  migrateLegacyTheme,
  readStoredSkinId,
  resolveSkinId,
  SKIN_STORAGE_KEY,
  SKINS,
} from './skins.js'

describe('skins', () => {
  /** @type {Map<string, string>} */
  let store
  /** @type {{ dataset: Record<string, string> }} */
  let html

  beforeEach(() => {
    store = new Map()
    html = { dataset: {} }
    globalThis.localStorage = {
      getItem: (key) => (store.has(key) ? store.get(key) : null),
      setItem: (key, value) => {
        store.set(key, String(value))
      },
      removeItem: (key) => {
        store.delete(key)
      },
    }
    globalThis.document = { documentElement: html }
  })

  afterEach(() => {
    delete globalThis.localStorage
    delete globalThis.document
  })

  it('registers Light/Dark Normal as the first packs', () => {
    assert.deepEqual(
      SKINS.map((s) => s.id),
      ['light-normal', 'dark-normal'],
    )
    assert.equal(DEFAULT_SKIN_ID, 'light-normal')
  })

  it('migrates legacy light/dark theme values', () => {
    assert.equal(migrateLegacyTheme('light'), 'light-normal')
    assert.equal(migrateLegacyTheme('dark'), 'dark-normal')
    assert.equal(migrateLegacyTheme('nope'), null)
    assert.equal(resolveSkinId('dark'), 'dark-normal')
    assert.equal(resolveSkinId('mystery'), 'light-normal')
  })

  it('reads skin id and migrates legacy ootp-theme storage', () => {
    store.set(LEGACY_THEME_STORAGE_KEY, 'dark')
    assert.equal(readStoredSkinId(), 'dark-normal')
    assert.equal(store.get(SKIN_STORAGE_KEY), 'dark-normal')
  })

  it('applies data-skin and derived data-theme, then persists both keys', () => {
    const id = applySkin('dark-normal')
    assert.equal(id, 'dark-normal')
    assert.equal(html.dataset.skin, 'dark-normal')
    assert.equal(html.dataset.theme, 'dark')
    assert.equal(store.get(SKIN_STORAGE_KEY), 'dark-normal')
    assert.equal(store.get(LEGACY_THEME_STORAGE_KEY), 'dark')
  })

  it('cycles through registered skins', () => {
    assert.equal(cycleSkin('light-normal'), 'dark-normal')
    assert.equal(cycleSkin('dark-normal'), 'light-normal')
  })
})
