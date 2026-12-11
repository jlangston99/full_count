/*
 * FILE GUIDE — storageKeys.js
 * What this is: localStorage key constants + dual-read helpers (SIM-491).
 * What the user sees: Authoring drafts, last-league, and sim prefs survive the
 * Full Count rename because old `ootp-*` keys are still read and migrated.
 * API endpoints: None; browser localStorage only.
 */

/** @typedef {{ primary: string, legacy?: string }} StorageKeySpec */

export const AUTHORING_LEAGUE_DRAFT_KEY = Object.freeze({
  primary: 'full-count-authoring:create-league',
  legacy: 'ootp-authoring:create-league',
})

export const AUTHORING_TOURNAMENT_DRAFT_KEY = Object.freeze({
  primary: 'full-count-authoring:create-tournament',
  legacy: 'ootp-authoring:create-tournament',
})

export const LAST_LEAGUE_HREF_KEY = Object.freeze({
  primary: 'full-count-last-league-href',
  legacy: 'ootp-last-league-href',
})

export const BULK_SIM_OPTION_KEY = Object.freeze({
  primary: 'full-count-bulk-sim-option-id',
  legacy: 'ootp-bulk-sim-option-id',
})

/**
 * Read a string from localStorage, falling back to a legacy key and migrating
 * the value to the primary key when found.
 * @param {StorageKeySpec} spec
 * @param {Pick<Storage, 'getItem' | 'setItem'> | null | undefined} storage
 * @returns {string | null}
 */
export function readStorageKey(spec, storage) {
  const store = storage === undefined ? globalThis.localStorage : storage
  if (!store) return null
  try {
    const primary = store.getItem(spec.primary)
    if (primary != null) return primary
    if (!spec.legacy) return null
    const legacy = store.getItem(spec.legacy)
    if (legacy == null) return null
    try {
      store.setItem(spec.primary, legacy)
    } catch {
      /* ignore quota / private-mode write failures */
    }
    return legacy
  } catch {
    return null
  }
}

/**
 * Write a string to the primary key (and clear the legacy key when present).
 * @param {StorageKeySpec} spec
 * @param {string} value
 * @param {Pick<Storage, 'setItem' | 'removeItem'> | null | undefined} storage
 * @returns {boolean}
 */
export function writeStorageKey(spec, value, storage) {
  const store = storage === undefined ? globalThis.localStorage : storage
  if (!store) return false
  try {
    store.setItem(spec.primary, value)
    if (spec.legacy) {
      try {
        store.removeItem(spec.legacy)
      } catch {
        /* ignore */
      }
    }
    return true
  } catch {
    return false
  }
}

/**
 * Remove primary and legacy keys.
 * @param {StorageKeySpec} spec
 * @param {Pick<Storage, 'removeItem'> | null | undefined} storage
 */
export function clearStorageKey(spec, storage) {
  const store = storage === undefined ? globalThis.localStorage : storage
  if (!store) return
  try {
    store.removeItem(spec.primary)
    if (spec.legacy) store.removeItem(spec.legacy)
  } catch {
    /* ignore */
  }
}
