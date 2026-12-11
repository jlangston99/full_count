/*
 * FILE GUIDE — devTools.js
 * What this is: Shared gate for commissioner debug UI (payload previews, raw result dumps).
 * What the user sees: Nothing directly — controls whether dev-only panels render.
 */

const STORAGE_KEY = 'ootp-dev-tools'
const QUERY_KEYS = ['devTools', 'VITE_DEV_TOOLS']

/**
 * Treat common truthy env/query/storage values as enabled.
 */
export function truthyDevFlag(value) {
  if (value == null || value === '') {
    return false
  }

  const normalized = String(value).trim().toLowerCase()
  return normalized === '1' || normalized === 'true' || normalized === 'yes' || normalized === 'on'
}

function readQueryDevToolsFlag() {
  if (typeof window === 'undefined') {
    return null
  }

  try {
    const params = new URLSearchParams(window.location.search)
    for (const key of QUERY_KEYS) {
      const value = params.get(key)
      if (value != null) {
        return value
      }
    }
  } catch {
    // ignore malformed URLs
  }

  return null
}

function readStorageDevToolsFlag() {
  if (typeof window === 'undefined') {
    return null
  }

  try {
    return localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

/**
 * Persist dev-tools toggle from the URL so staging/debug sessions survive navigation.
 */
export function syncDevToolsFromQuery() {
  if (typeof window === 'undefined') {
    return
  }

  const queryValue = readQueryDevToolsFlag()
  if (queryValue == null) {
    return
  }

  try {
    if (truthyDevFlag(queryValue)) {
      localStorage.setItem(STORAGE_KEY, '1')
      return
    }

    const normalized = String(queryValue).trim().toLowerCase()
    if (normalized === '0' || normalized === 'false' || normalized === 'off' || normalized === 'no') {
      localStorage.removeItem(STORAGE_KEY)
    }
  } catch {
    // ignore storage errors
  }
}

/**
 * Whether commissioner debug UI (payload previews, raw sim dumps) should render.
 * Enabled in Vite dev, when VITE_DEV_TOOLS=1 at build time, or via ?devTools=1 / localStorage.
 */
export function isDevToolsEnabled(options = {}) {
  const env = options.env ?? import.meta.env
  if (options.dev ?? env.DEV) {
    return true
  }

  if (truthyDevFlag(options.viteDevTools ?? env.VITE_DEV_TOOLS)) {
    return true
  }

  if (truthyDevFlag(options.query ?? readQueryDevToolsFlag())) {
    return true
  }

  return truthyDevFlag(options.storage ?? readStorageDevToolsFlag())
}
