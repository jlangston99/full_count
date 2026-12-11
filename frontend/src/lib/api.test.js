import assert from 'node:assert/strict'
import { afterEach, beforeEach, describe, it } from 'node:test'

import {
  buildCacheStorageKey,
  buildNonJsonApiError,
  clearJsonCache,
  getJsonCacheSaveId,
  mutationCachePrefix,
  normalizeJsonCacheSaveId,
  readCachedJson,
  refreshAfterSim,
  setJsonCacheSaveId,
  writeCachedJson,
} from './api.js'

function createMemoryStorage() {
  const map = new Map()
  return {
    get length() {
      return map.size
    },
    key(index) {
      return [...map.keys()][index] ?? null
    },
    getItem(key) {
      return map.has(key) ? map.get(key) : null
    },
    setItem(key, value) {
      map.set(String(key), String(value))
    },
    removeItem(key) {
      map.delete(String(key))
    },
    clear() {
      map.clear()
    },
  }
}

describe('buildNonJsonApiError', () => {
  it('includes status, path, and body snippet', () => {
    const html = '<!DOCTYPE html><html><body>Bad Gateway</body></html>'
    const error = buildNonJsonApiError('/api/world/save', 502, html)

    assert.equal(error.status, 502)
    assert.equal(error.path, '/api/world/save')
    assert.equal(error.isNonJsonResponse, true)
    assert.match(error.message, /502/)
    assert.match(error.message, /\/api\/world\/save/)
    assert.match(error.message, /Bad Gateway/)
    assert.ok(error.bodySnippet.includes('Bad Gateway'))
  })

  it('truncates long bodies to 200 characters', () => {
    const long = 'x'.repeat(400)
    const error = buildNonJsonApiError('/api/health', 500, long)

    assert.equal(error.bodySnippet.length, 200)
    assert.match(error.message, /Response snippet:/)
  })

  it('hints backend down for status 0 and points at supervisor Restart', () => {
    const error = buildNonJsonApiError('/api/world/save', 0, '')

    assert.match(error.message, /backend may be down/i)
    assert.match(error.message, /127\.0\.0\.1:8000/)
    assert.match(error.message, /start-dev\.ps1/)
    assert.match(error.message, /\bR\b/)
  })
})

describe('sessionStorage JSON cache', () => {
  beforeEach(() => {
    globalThis.sessionStorage = createMemoryStorage()
    setJsonCacheSaveId('none')
    clearJsonCache()
  })

  afterEach(() => {
    clearJsonCache()
  })

  it('normalizes Windows save paths for cache ids', () => {
    assert.equal(
      normalizeJsonCacheSaveId('C:\\saves\\World.sim'),
      'c:/saves/world.sim',
    )
    assert.equal(normalizeJsonCacheSaveId(null), 'none')
  })

  it('builds save-scoped storage keys', () => {
    setJsonCacheSaveId('C:\\saves\\A.sim')
    const key = buildCacheStorageKey('/api/standings')
    assert.match(key, /^ootp-json-cache:/)
    assert.ok(key.includes('|/api/standings'))
    assert.ok(key.includes(encodeURIComponent('c:/saves/a.sim')))
  })

  it('reads and writes under the active save namespace', () => {
    setJsonCacheSaveId('save-a')
    writeCachedJson('/api/standings', { rows: [1] })
    assert.deepEqual(readCachedJson('/api/standings'), { rows: [1] })

    setJsonCacheSaveId('save-b')
    assert.equal(readCachedJson('/api/standings'), null)

    writeCachedJson('/api/standings', { rows: [2] })
    assert.deepEqual(readCachedJson('/api/standings'), { rows: [2] })
  })

  it('wipes cache when switching saves', () => {
    setJsonCacheSaveId('save-a')
    writeCachedJson('/api/players', [{ id: 1 }])
    setJsonCacheSaveId('save-b')
    setJsonCacheSaveId('save-a')
    assert.equal(readCachedJson('/api/players'), null)
  })

  it('binds save id from world status payloads', () => {
    setJsonCacheSaveId({
      has_active: true,
      active: { path: 'D:\\games\\Cup.sim', filename: 'Cup.sim' },
    })
    assert.equal(getJsonCacheSaveId(), 'd:/games/cup.sim')
  })

  it('clears by API path prefix across the active save', () => {
    setJsonCacheSaveId('save-a')
    writeCachedJson('/api/standings', { a: 1 })
    writeCachedJson('/api/standings?league=1', { a: 2 })
    writeCachedJson('/api/players', { a: 3 })
    clearJsonCache('/api/standings')
    assert.equal(readCachedJson('/api/standings'), null)
    assert.equal(readCachedJson('/api/standings?league=1'), null)
    assert.deepEqual(readCachedJson('/api/players'), { a: 3 })
  })

  it('refreshAfterSim clears large table prefixes', () => {
    setJsonCacheSaveId('save-a')
    writeCachedJson('/api/standings', { stale: true })
    writeCachedJson('/api/leaderboards/batting', { stale: true })
    writeCachedJson('/api/players?limit=500', { stale: true })
    writeCachedJson('/api/world/status', { keep: true })
    refreshAfterSim()
    assert.equal(readCachedJson('/api/standings'), null)
    assert.equal(readCachedJson('/api/leaderboards/batting'), null)
    assert.equal(readCachedJson('/api/players?limit=500'), null)
    assert.deepEqual(readCachedJson('/api/world/status'), { keep: true })
  })

  it('derives mutation cache prefixes for list invalidation', () => {
    assert.equal(mutationCachePrefix('/api/leagues/3'), '/api/leagues')
    assert.equal(mutationCachePrefix('/api/players/9/skills'), '/api/players')
    assert.equal(mutationCachePrefix('/api/regions/custom/1?x=1'), '/api/regions')
    assert.equal(mutationCachePrefix('/api/standings'), '/api/standings')
  })
})
