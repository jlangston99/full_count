/*
 * FILE GUIDE — api.js
 * What this is: Shared HTTP client and React hooks for loading JSON from the backend.
 * What the user sees: Data on every page — loading spinners, cached responses, and refresh after sim.
 * API endpoints: All /api/* paths; wraps fetch with JSON parsing and sessionStorage cache
 */
// --- Section: Imports ---
import { useCallback, useEffect, useState } from 'react'


// --- Section: Constants ---
const CACHE_PREFIX = 'ootp-json-cache:'
const SAVE_ID_STORAGE_KEY = 'ootp-json-cache-save-id'
const CACHE_KEY_SEP = '|'
const SAVE_CACHE_HEADER = 'X-Full-Count-Save'

/** Live reads (standings, in-progress cups, rosters) expire quickly or on sim invalidation. */
export const CACHE_TTL_LIVE_MS = 45 * 1000
/** Ordinary catalog pages keep the previous 10-minute default. */
export const CACHE_TTL_DEFAULT_MS = 10 * 60 * 1000
/** Archived almanac/history snapshots and completed-game logs stay longer, still save-scoped. */
export const CACHE_TTL_STABLE_MS = 24 * 60 * 60 * 1000

/** In-flight GET promises keyed by save+path — dedupe concurrent identical requests. */
const inflightGets = new Map()

let globalRefreshGeneration = 0
const globalRefreshListeners = new Set()

/**
 * Active world/save id for cache namespacing. Persisted so reloads keep the same key space.
 */
let activeSaveId = readStoredSaveId()

function readStoredSaveId() {
  try {
    return sessionStorage.getItem(SAVE_ID_STORAGE_KEY) || 'none'
  } catch {
    return 'none'
  }
}

function persistSaveId(saveId) {
  try {
    sessionStorage.setItem(SAVE_ID_STORAGE_KEY, saveId)
  } catch {
    // ignore quota / private mode
  }
}

/**
 * Normalize a world path/filename into a stable cache namespace id.
 */
export function normalizeJsonCacheSaveId(saveId) {
  if (saveId == null || saveId === '') {
    return 'none'
  }
  return String(saveId).replace(/\\/g, '/').toLowerCase()
}

/**
 * Bind the JSON cache to the active world. Clears the cache when the save changes.
 * Pass a world status payload or a raw path/filename string.
 */
export function setJsonCacheSaveId(saveIdOrStatus) {
  let raw = saveIdOrStatus
  if (saveIdOrStatus && typeof saveIdOrStatus === 'object') {
    raw =
      saveIdOrStatus.active?.path ||
      saveIdOrStatus.active?.filename ||
      saveIdOrStatus.status?.active?.path ||
      saveIdOrStatus.status?.active?.filename ||
      saveIdOrStatus.path ||
      null
  }
  const next = normalizeJsonCacheSaveId(raw)
  if (next === activeSaveId) {
    return activeSaveId
  }
  clearJsonCache()
  activeSaveId = next
  persistSaveId(next)
  return activeSaveId
}

export function getJsonCacheSaveId() {
  return activeSaveId
}

/**
 * Combine VITE_API_BASE_URL with a relative API path.
 */
function buildApiUrl(path) {
  const base = import.meta.env?.VITE_API_BASE_URL?.replace(/\/$/, '') ?? ''
  return `${base}${path}`
}

/**
 * sessionStorage key for a GET path under the active save namespace.
 * Format: ootp-json-cache:{encodedSaveId}|{path}
 */
export function buildCacheStorageKey(path, saveId = activeSaveId) {
  return `${CACHE_PREFIX}${encodeURIComponent(saveId)}${CACHE_KEY_SEP}${path}`
}

/**
 * Extract the API path from a storage key (supports legacy keys without save id).
 */
function apiPathFromStorageKey(key) {
  const rest = key.slice(CACHE_PREFIX.length)
  const sep = rest.indexOf(CACHE_KEY_SEP)
  if (sep === -1) {
    return rest
  }
  return rest.slice(sep + 1)
}

function apiPathname(path) {
  if (!path || typeof path !== 'string') {
    return ''
  }
  return path.split('?')[0]
}

/**
 * Archived snapshots that may stay cached longer than live league/cup reads.
 */
export function isStableCachePath(path) {
  const bare = apiPathname(path)
  if (bare.startsWith('/api/almanac')) {
    return true
  }
  if (bare.startsWith('/api/history/')) {
    return true
  }
  return /^\/api\/games\/\d+\/log$/.test(bare)
}

/**
 * Live or in-progress reads that must not linger as long as catalog pages.
 */
export function isLiveCachePath(path) {
  const bare = apiPathname(path)
  if (isStableCachePath(bare)) {
    return false
  }
  if (
    bare === '/api/standings' ||
    bare.startsWith('/api/standings/') ||
    bare === '/api/results' ||
    bare.startsWith('/api/results/') ||
    bare === '/api/news' ||
    bare.startsWith('/api/news/') ||
    bare === '/api/season/state' ||
    bare === '/api/season/years' ||
    bare === '/api/tournaments' ||
    bare.startsWith('/api/tournaments/') ||
    bare === '/api/sim/offseason-report' ||
    bare === '/api/club-rankings' ||
    bare.startsWith('/api/club-rankings/') ||
    bare === '/api/hof' ||
    bare.startsWith('/api/hof/')
  ) {
    return true
  }
  return /^\/api\/teams\/\d+\/(roster|stats)$/.test(bare)
}

/** TTL class for a GET path: live, stable, or default. */
export function cacheTtlClassForPath(path) {
  if (isStableCachePath(path)) {
    return 'stable'
  }
  if (isLiveCachePath(path)) {
    return 'live'
  }
  return 'default'
}

/** Milliseconds a cached GET stays fresh for this path. */
export function cacheTtlMsForPath(path) {
  const ttlClass = cacheTtlClassForPath(path)
  if (ttlClass === 'stable') {
    return CACHE_TTL_STABLE_MS
  }
  if (ttlClass === 'live') {
    return CACHE_TTL_LIVE_MS
  }
  return CACHE_TTL_DEFAULT_MS
}

/**
 * Proven frozen almanac snapshots that may use the browser HTTP cache.
 * Year catalogs and live/mutable JSON stay uncached at the HTTP layer.
 */
export function isHttpCacheableAlmanacPath(path) {
  const bare = apiPathname(path)
  return (
    /^\/api\/almanac\/year\/\d+$/.test(bare) ||
    /^\/api\/almanac\/league\/\d+\/season\/\d+$/.test(bare) ||
    /^\/api\/almanac\/tournament\/\d+$/.test(bare)
  )
}

/**
 * Read a cached API response from sessionStorage if still fresh.
 */
export function readCachedJson(path) {
  try {
    const storageKey = buildCacheStorageKey(path)
    const raw = sessionStorage.getItem(storageKey)
    if (!raw) {
      return null
    }
    const parsed = JSON.parse(raw)
    if (!parsed || Date.now() - parsed.ts > cacheTtlMsForPath(path)) {
      sessionStorage.removeItem(storageKey)
      return null
    }
    return parsed.data
  } catch {
    return null
  }
}

/**
 * Store an API response in sessionStorage with a timestamp.
 */
export function writeCachedJson(path, data) {
  try {
    sessionStorage.setItem(
      buildCacheStorageKey(path),
      JSON.stringify({ data, ts: Date.now() }),
    )
  } catch {
    // ignore quota errors
  }
}

/**
 * Remove cached API responses. With no matcher, clears everything under CACHE_PREFIX.
 * Matcher may be a string prefix or a predicate(apiPath) => boolean.
 */
export function clearJsonCache(matcher) {
  try {
    const keys = []
    for (let index = 0; index < sessionStorage.length; index += 1) {
      const key = sessionStorage.key(index)
      if (key?.startsWith(CACHE_PREFIX)) {
        keys.push(key)
      }
    }
    keys.forEach((key) => {
      const path = apiPathFromStorageKey(key)
      const shouldClear =
        matcher == null ||
        (typeof matcher === 'string' && path.startsWith(matcher)) ||
        (typeof matcher === 'function' && matcher(path))
      if (shouldClear) {
        sessionStorage.removeItem(key)
      }
    })
  } catch {
    // ignore storage errors
  }
}

/**
 * Resource prefix used to invalidate related list/detail caches after a mutation.
 * `/api/leagues/3` → `/api/leagues`; `/api/players/1/skills` → `/api/players`
 */
export function mutationCachePrefix(path) {
  if (!path || typeof path !== 'string') {
    return null
  }
  const bare = path.split('?')[0]
  const match = bare.match(/^(\/api\/[^/]+)/)
  return match ? match[1] : null
}

function invalidateAfterMutation(path) {
  const prefix = mutationCachePrefix(path)
  if (prefix) {
    clearJsonCache(prefix)
  }
}

/** Default client timeout for world save (checkpoint + copy can be slow). */
export const SAVE_REQUEST_TIMEOUT_MS = 120_000

/**
 * Build a rich Error when an /api/* response body is not JSON (proxy HTML, crash, etc.).
 */
export function buildNonJsonApiError(path, status, text) {
  const snippet = (text || '').slice(0, 200).replace(/\s+/g, ' ').trim()
  const base = `API returned a non-JSON response (HTTP ${status} ${path}).`
  const hint =
    status === 0 || status >= 502
      ? ' The backend may be down — in the start-dev.ps1 supervisor press R (or B for backend only), run .\\scripts\\restart-dev.ps1, or restart the server on http://127.0.0.1:8000.'
      : ' The server may have crashed or returned HTML instead of JSON.'
  const detail = snippet ? ` Response snippet: ${snippet}` : ''
  const error = new Error(`${base}${hint}${detail}`)
  error.status = status
  error.path = path
  error.bodySnippet = snippet || null
  error.isNonJsonResponse = true
  return error
}

/**
 * Low-level fetch wrapper that parses JSON and throws on HTTP errors.
 */
export async function apiFetch(path, options = {}) {
  const { body, headers, timeoutMs, ...rest } = options
  const isFormData = typeof FormData !== 'undefined' && body instanceof FormData

  let timeoutId
  let signal = rest.signal
  if (timeoutMs != null && timeoutMs > 0) {
    const controller = new AbortController()
    timeoutId = setTimeout(() => controller.abort(), timeoutMs)
    signal = controller.signal
  }

  const method = String(rest.method || 'GET').toUpperCase()
  const cacheMode =
    rest.cache ||
    (method === 'GET' && isHttpCacheableAlmanacPath(path) ? 'default' : 'no-store')

  let response
  try {
    response = await fetch(buildApiUrl(path), {
      ...rest,
      signal,
      cache: cacheMode,
      headers: {
        Accept: 'application/json',
        [SAVE_CACHE_HEADER]: activeSaveId,
        ...(body !== undefined && !isFormData ? { 'Content-Type': 'application/json' } : {}),
        ...headers,
      },
      body: body === undefined ? undefined : isFormData ? body : JSON.stringify(body),
    })
  } catch (fetchError) {
    if (fetchError?.name === 'AbortError') {
      const error = new Error(`Request timed out (${path}).`)
      error.status = 0
      error.path = path
      error.code = 'timeout'
      throw error
    }
    throw fetchError
  } finally {
    if (timeoutId) {
      clearTimeout(timeoutId)
    }
  }

  const text = await response.text()
  let payload = null

  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      const contentType = response.headers.get('content-type') || ''
      if (contentType.includes('application/json') || path.startsWith('/api/')) {
        // Vite proxy returns HTML/plain text when the backend is down (ECONNREFUSED)
        // or crashes mid-request — not a JSON API error body.
        throw buildNonJsonApiError(path, response.status, text)
      }
      payload = text
    }
  } else if (!response.ok && path.startsWith('/api/')) {
    // Proxy failures often yield an empty body with a 5xx status.
    throw buildNonJsonApiError(path, response.status, text)
  }

  if (!response.ok) {
    const detail = payload && typeof payload === 'object' ? payload.detail : null
    const message =
      (typeof detail === 'string' && detail) ||
      (detail && typeof detail === 'object' && detail.message) ||
      (typeof detail === 'object' && detail ? JSON.stringify(detail) : null) ||
      response.statusText ||
      'Request failed.'

    const error = new Error(typeof message === 'string' ? message : JSON.stringify(message))
    error.status = response.status
    error.payload = payload
    error.code = detail && typeof detail === 'object' ? detail.code : undefined
    throw error
  }

  return payload
}

/**
 * GET request expecting a JSON response body. Deduplicates in-flight identical paths.
 */
export function getJson(path) {
  const inflightKey = `${activeSaveId}|${path}`
  if (inflightGets.has(inflightKey)) {
    return inflightGets.get(inflightKey)
  }
  const promise = apiFetch(path).finally(() => {
    inflightGets.delete(inflightKey)
  })
  inflightGets.set(inflightKey, promise)
  return promise
}

/**
 * GET /api/health — quick reachability check before destructive/slow ops.
 */
export function checkApiHealth() {
  return getJson('/api/health')
}

/**
 * POST request with JSON body. Clears the mutated resource cache prefix on success.
 */
export async function postJson(path, body, options = {}) {
  const payload = await apiFetch(path, { method: 'POST', body: body ?? {}, ...options })
  invalidateAfterMutation(path)
  if (typeof path === 'string' && path.startsWith('/api/sim')) {
    refreshAfterSim()
  }
  return payload
}

/**
 * PATCH request with JSON body. Clears the mutated resource cache prefix on success.
 */
export async function patchJson(path, body) {
  const payload = await apiFetch(path, { method: 'PATCH', body })
  invalidateAfterMutation(path)
  return payload
}

/**
 * PUT request with JSON body. Clears the mutated resource cache prefix on success.
 */
export async function putJson(path, body) {
  const payload = await apiFetch(path, { method: 'PUT', body: body ?? {} })
  invalidateAfterMutation(path)
  return payload
}

/**
 * DELETE request, optionally with JSON body. Clears the mutated resource cache prefix on success.
 */
export async function deleteJson(path, body) {
  const payload = await apiFetch(path, { method: 'DELETE', body })
  invalidateAfterMutation(path)
  return payload
}

// --- Section: Global refresh (after sim) ---

/**
 * Paths that almost always change after any simulation step.
 */
export const SIM_INVALIDATION_PREFIXES = [
  '/api/season/state',
  '/api/season/years',
  '/api/standings',
  '/api/results',
  '/api/news',
  '/api/storylines',
  '/api/transactions',
  '/api/calendar',
  '/api/teams',
  '/api/leagues',
  '/api/players',
  '/api/tournaments',
  '/api/history',
  '/api/games',
  '/api/nations',
  '/api/stats',
  '/api/leaderboards',
  '/api/almanac',
  '/api/hof',
  '/api/club-rankings',
  '/api/sim/offseason-report',
  '/api/parks',
  '/api/commissioner',
]

/**
 * Invalidate simulation-affected caches and notify active hooks to refetch.
 * Prefer this over wiping every cached endpoint.
 */
export function refreshAfterSim() {
  clearJsonCache((path) => SIM_INVALIDATION_PREFIXES.some((prefix) => path.startsWith(prefix)))
  globalRefreshGeneration += 1
  globalRefreshListeners.forEach((listener) => listener(globalRefreshGeneration))
}

/** @deprecated Use refreshAfterSim — kept as alias for existing call sites. */
export function refreshAllJson() {
  refreshAfterSim()
}

/**
 * React hook that loads and caches JSON from a GET endpoint.
 * Fresh sessionStorage hits skip the network; reload() and refreshAfterSim() force refetch.
 */
export function useJson(path, { enabled = true, deps = [] } = {}) {
  const shouldFetch = enabled && Boolean(path)
  const cached = shouldFetch ? readCachedJson(path) : null
  const [data, setData] = useState(() => cached)
  const [loading, setLoading] = useState(() => shouldFetch && cached === null)
  const [error, setError] = useState(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [globalRefreshToken, setGlobalRefreshToken] = useState(globalRefreshGeneration)
  const [seenPath, setSeenPath] = useState(path)

  // Keep displayed data aligned when the path changes without syncing setState in effects.
  if (shouldFetch && path !== seenPath) {
    setSeenPath(path)
    setData(cached)
    setLoading(cached === null)
    setError(null)
  }

  const reload = useCallback(() => {
    if (path) {
      clearJsonCache(path)
    }
    setReloadToken((value) => value + 1)
  }, [path])

  useEffect(() => {
    function onGlobalRefresh(generation) {
      setGlobalRefreshToken(generation)
    }

    globalRefreshListeners.add(onGlobalRefresh)
    return () => {
      globalRefreshListeners.delete(onGlobalRefresh)
    }
  }, [])

  useEffect(() => {
    if (!shouldFetch) {
      return undefined
    }

    let cancelled = false

    async function run() {
      const cachedNow = readCachedJson(path)
      if (cachedNow != null) {
        if (!cancelled) {
          setData(cachedNow)
          setLoading(false)
          setError(null)
        }
        return
      }

      try {
        const payload = await getJson(path)
        if (!cancelled) {
          setData(payload)
          writeCachedJson(path, payload)
          setError(null)
        }
      } catch (requestError) {
        if (!cancelled) {
          setError(requestError)
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    run()

    return () => {
      cancelled = true
    }
  }, [shouldFetch, path, reloadToken, globalRefreshToken, ...deps])

  return {
    data: shouldFetch ? data : null,
    loading: shouldFetch ? loading : false,
    error: shouldFetch ? error : null,
    reload,
  }
}

/**
 * React hook wrapping an async action with loading and error state.
 */
export function useApiAction(action) {
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  const execute = useCallback(
    async (...args) => {
      setLoading(true)
      setError(null)

      try {
        return await action(...args)
      } catch (actionError) {
        setError(actionError)
        throw actionError
      } finally {
        setLoading(false)
      }
    },
    [action],
  )

  return { execute, loading, error }
}
