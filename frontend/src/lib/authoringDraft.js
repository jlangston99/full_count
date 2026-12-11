/*
 * FILE GUIDE — authoringDraft.js
 * What this is: Helpers to save and restore half-finished league/tournament forms in localStorage.
 * What the user sees: Draft forms survive a page refresh while creating leagues or tournaments.
 * API endpoints: None; only reads/writes browser localStorage.
 *
 * SIM-491: storageKey may be a string or a { primary, legacy } spec so old
 * `ootp-authoring:*` drafts still load after the Full Count rename.
 */

import { clearStorageKey, readStorageKey, writeStorageKey } from './storageKeys.js'

function isKeySpec(storageKey) {
  return Boolean(storageKey && typeof storageKey === 'object' && storageKey.primary)
}

// --- Section: Read draft ---
/**
 * Load a previously saved authoring draft from localStorage, or null if missing or corrupt.
 * @param {string | { primary: string, legacy?: string }} storageKey
 */
export function readAuthoringDraft(storageKey) {
  try {
    const raw = isKeySpec(storageKey)
      ? readStorageKey(storageKey)
      : localStorage.getItem(storageKey)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

// --- Section: Write draft ---
/**
 * Persist the current form state under the given storage key.
 * Returns false if the browser refuses (quota exceeded, private mode, etc.).
 * @param {string | { primary: string, legacy?: string }} storageKey
 * @param {unknown} value
 */
export function writeAuthoringDraft(storageKey, value) {
  try {
    const serialized = JSON.stringify(value)
    if (isKeySpec(storageKey)) {
      return writeStorageKey(storageKey, serialized)
    }
    localStorage.setItem(storageKey, serialized)
    return true
  } catch {
    return false
  }
}

// --- Section: Clear draft ---
/**
 * Remove a saved draft after successful submit or explicit discard.
 * @param {string | { primary: string, legacy?: string }} storageKey
 */
export function clearAuthoringDraft(storageKey) {
  try {
    if (isKeySpec(storageKey)) {
      clearStorageKey(storageKey)
      return
    }
    localStorage.removeItem(storageKey)
  } catch {
    // ignore storage errors
  }
}
