/*
 * FILE GUIDE — bracketPrefs.js
 * What this is: Small persisted view preferences for bracket pages.
 * What the user sees: Bracket seed numbers can be hidden; the choice survives
 *   reloads. Seeding itself is untouched — this is display-only.
 * API endpoints: None; reads/writes browser localStorage.
 */

export const BRACKET_SHOW_SEEDS_STORAGE_KEY = 'ootp-bracket-show-seeds'

/**
 * Whether bracket seed badges (#1, #2, …) should render.
 * Defaults to true to match the historical bracket UI.
 */
export function readShowBracketSeeds(storage) {
  const store = storage === undefined ? globalThis.localStorage : storage
  if (!store || typeof store.getItem !== 'function') return true
  try {
    const stored = store.getItem(BRACKET_SHOW_SEEDS_STORAGE_KEY)
    if (stored === '0') return false
    if (stored === '1') return true
  } catch {
    // ignore storage errors (private mode / disabled storage)
  }
  return true
}

/**
 * Persist the seed visibility choice. Returns the value that should be used.
 */
export function writeShowBracketSeeds(show, storage) {
  const store = storage === undefined ? globalThis.localStorage : storage
  const next = show !== false
  if (store && typeof store.setItem === 'function') {
    try {
      store.setItem(BRACKET_SHOW_SEEDS_STORAGE_KEY, next ? '1' : '0')
    } catch {
      // ignore storage errors (private mode / disabled storage)
    }
  }
  return next
}

/**
 * React-free state initializer for the bracket toolbar toggle.
 */
export function initialShowBracketSeeds(storage) {
  return readShowBracketSeeds(storage)
}
