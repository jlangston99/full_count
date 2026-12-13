import assert from 'node:assert/strict'
import { afterEach, beforeEach, describe, it } from 'node:test'

import {
  CACHE_TTL_DEFAULT_MS,
  CACHE_TTL_LIVE_MS,
  CACHE_TTL_STABLE_MS,
  buildCacheStorageKey,
  buildNonJsonApiError,
  cacheTtlClassForPath,
  cacheTtlMsForPath,
  clearJsonCache,
  getJson,
  getJsonCacheSaveId,
  isHttpCacheableAlmanacPath,
  mutationCachePrefix,
  normalizeJsonCacheSaveId,
  postJson,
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

  it('refreshAfterSim clears almanac, hof, offseason, and club-ranking reads', () => {
    setJsonCacheSaveId('save-a')
    writeCachedJson('/api/almanac/year/2024', { stale: true })
    writeCachedJson('/api/almanac/years', { stale: true })
    writeCachedJson('/api/hof', { stale: true })
    writeCachedJson('/api/club-rankings', { stale: true })
    writeCachedJson('/api/sim/offseason-report', { stale: true })
    writeCachedJson('/api/season/years', { stale: true })
    writeCachedJson('/api/parks/3', { stale: true })
    writeCachedJson('/api/commissioner/franchise-events', { stale: true })
    writeCachedJson('/api/world/status', { keep: true })
    refreshAfterSim()
    assert.equal(readCachedJson('/api/almanac/year/2024'), null)
    assert.equal(readCachedJson('/api/almanac/years'), null)
    assert.equal(readCachedJson('/api/hof'), null)
    assert.equal(readCachedJson('/api/club-rankings'), null)
    assert.equal(readCachedJson('/api/sim/offseason-report'), null)
    assert.equal(readCachedJson('/api/season/years'), null)
    assert.equal(readCachedJson('/api/parks/3'), null)
    assert.equal(readCachedJson('/api/commissioner/franchise-events'), null)
    assert.deepEqual(readCachedJson('/api/world/status'), { keep: true })
  })

  it('derives mutation cache prefixes for list invalidation', () => {
    assert.equal(mutationCachePrefix('/api/leagues/3'), '/api/leagues')
    assert.equal(mutationCachePrefix('/api/players/9/skills'), '/api/players')
    assert.equal(mutationCachePrefix('/api/regions/custom/1?x=1'), '/api/regions')
    assert.equal(mutationCachePrefix('/api/standings'), '/api/standings')
  })

  it('classifies live, stable, and default cache TTLs', () => {
    assert.equal(cacheTtlClassForPath('/api/standings?league=1'), 'live')
    assert.equal(cacheTtlClassForPath('/api/teams/4/roster'), 'live')
    assert.equal(cacheTtlClassForPath('/api/tournaments/9'), 'live')
    assert.equal(cacheTtlClassForPath('/api/club-rankings'), 'live')
    assert.equal(cacheTtlClassForPath('/api/hof'), 'live')
    assert.equal(cacheTtlClassForPath('/api/sim/offseason-report'), 'live')
    assert.equal(cacheTtlMsForPath('/api/standings'), CACHE_TTL_LIVE_MS)

    assert.equal(cacheTtlClassForPath('/api/almanac/year/2024'), 'stable')
    assert.equal(cacheTtlClassForPath('/api/history/standings/2023'), 'stable')
    assert.equal(cacheTtlClassForPath('/api/games/12/log'), 'stable')
    assert.equal(cacheTtlMsForPath('/api/almanac/year/2024'), CACHE_TTL_STABLE_MS)

    assert.equal(cacheTtlClassForPath('/api/leagues'), 'default')
    assert.equal(cacheTtlMsForPath('/api/leagues'), CACHE_TTL_DEFAULT_MS)
    assert.ok(CACHE_TTL_STABLE_MS > CACHE_TTL_DEFAULT_MS)
    assert.ok(CACHE_TTL_DEFAULT_MS > CACHE_TTL_LIVE_MS)
  })

  it('expires live standings before archived almanac snapshots', () => {
    setJsonCacheSaveId('save-a')
    writeCachedJson('/api/standings', { live: true })
    writeCachedJson('/api/almanac/year/2024', { archived: true })
    writeCachedJson('/api/leagues', { catalog: true })

    const age = (path, ageMs) => {
      const key = buildCacheStorageKey(path)
      const parsed = JSON.parse(sessionStorage.getItem(key))
      parsed.ts = Date.now() - ageMs
      sessionStorage.setItem(key, JSON.stringify(parsed))
    }

    age('/api/standings', CACHE_TTL_LIVE_MS + 1)
    age('/api/almanac/year/2024', CACHE_TTL_DEFAULT_MS + 1)
    age('/api/leagues', CACHE_TTL_DEFAULT_MS + 1)

    assert.equal(readCachedJson('/api/standings'), null)
    assert.deepEqual(readCachedJson('/api/almanac/year/2024'), { archived: true })
    assert.equal(readCachedJson('/api/leagues'), null)
  })

  it('only marks proven almanac snapshots as HTTP-cacheable', () => {
    assert.equal(isHttpCacheableAlmanacPath('/api/almanac/year/2024'), true)
    assert.equal(isHttpCacheableAlmanacPath('/api/almanac/league/3/season/2024'), true)
    assert.equal(isHttpCacheableAlmanacPath('/api/almanac/tournament/8'), true)
    assert.equal(isHttpCacheableAlmanacPath('/api/almanac/years'), false)
    assert.equal(isHttpCacheableAlmanacPath('/api/standings'), false)
    assert.equal(isHttpCacheableAlmanacPath('/api/tournaments/8'), false)
    assert.equal(isHttpCacheableAlmanacPath('/api/teams/1/roster'), false)
  })
})

describe('GET cache and mutation invalidation', () => {
  const originalFetch = globalThis.fetch

  beforeEach(() => {
    globalThis.sessionStorage = createMemoryStorage()
    setJsonCacheSaveId('save-a')
    clearJsonCache()
  })

  afterEach(() => {
    globalThis.fetch = originalFetch
    clearJsonCache()
  })

  function jsonResponse(payload, status = 200) {
    return {
      ok: status >= 200 && status < 300,
      status,
      statusText: 'OK',
      headers: { get: (name) => (String(name).toLowerCase() === 'content-type' ? 'application/json' : null) },
      text: async () => JSON.stringify(payload),
    }
  }

  it('dedupes in-flight GETs for the same save-scoped path', async () => {
    let calls = 0
    globalThis.fetch = async () => {
      calls += 1
      await new Promise((resolve) => setTimeout(resolve, 25))
      return jsonResponse({ rows: [1] })
    }

    const [first, second] = await Promise.all([getJson('/api/standings'), getJson('/api/standings')])
    assert.equal(calls, 1)
    assert.deepEqual(first, { rows: [1] })
    assert.deepEqual(second, { rows: [1] })
  })

  it('uses no-store for live JSON and default HTTP cache for archived almanac', async () => {
    const modes = []
    globalThis.fetch = async (_url, options) => {
      modes.push(options.cache)
      return jsonResponse({ ok: true })
    }

    await getJson('/api/standings')
    await getJson('/api/almanac/year/2024')
    await getJson('/api/almanac/years')
    assert.deepEqual(modes, ['no-store', 'default', 'no-store'])
  })

  it('invalidates the mutated resource prefix after postJson', async () => {
    writeCachedJson('/api/leagues', { stale: true })
    writeCachedJson('/api/leagues/3', { stale: true })
    writeCachedJson('/api/standings', { keep: true })
    globalThis.fetch = async () => jsonResponse({ ok: true })

    await postJson('/api/leagues/3', { name: 'Renamed' })
    assert.equal(readCachedJson('/api/leagues'), null)
    assert.equal(readCachedJson('/api/leagues/3'), null)
    assert.deepEqual(readCachedJson('/api/standings'), { keep: true })
  })

  it('sim mutations refresh almanac and offseason caches', async () => {
    writeCachedJson('/api/almanac/year/2024', { stale: true })
    writeCachedJson('/api/sim/offseason-report', { stale: true })
    writeCachedJson('/api/world/status', { keep: true })
    globalThis.fetch = async () => jsonResponse({ ok: true })

    await postJson('/api/sim/offseason-confirm', { accept: true })
    assert.equal(readCachedJson('/api/almanac/year/2024'), null)
    assert.equal(readCachedJson('/api/sim/offseason-report'), null)
    assert.deepEqual(readCachedJson('/api/world/status'), { keep: true })
  })
})
