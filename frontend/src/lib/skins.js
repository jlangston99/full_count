/*
 * FILE GUIDE — skins.js
 * What this is: Multi-skin registry, persistence, and documentElement wiring (SIM-381).
 * What the user sees: Skin choice (Light/Dark Normal today; more packs later) persists across visits.
 */

/** @typedef {'light' | 'dark'} ColorScheme */

/**
 * @typedef {object} SkinDefinition
 * @property {string} id
 * @property {string} label
 * @property {ColorScheme} colorScheme
 */

/** Primary persistence key for skin id. */
export const SKIN_STORAGE_KEY = 'ootp-skin'

/** Legacy light/dark key — migrated into SKIN_STORAGE_KEY on read. */
export const LEGACY_THEME_STORAGE_KEY = 'ootp-theme'

/** Built-in skins. Phase 2+ adds packs here (+ matching CSS `data-skin` token blocks). */
export const SKINS = Object.freeze([
  Object.freeze({
    id: 'light-normal',
    label: 'Light Normal',
    colorScheme: /** @type {ColorScheme} */ ('light'),
  }),
  Object.freeze({
    id: 'dark-normal',
    label: 'Dark Normal',
    colorScheme: /** @type {ColorScheme} */ ('dark'),
  }),
])

const SKIN_BY_ID = new Map(SKINS.map((skin) => [skin.id, skin]))

export const DEFAULT_SKIN_ID = 'light-normal'

/**
 * @param {string | null | undefined} value
 * @returns {SkinDefinition | null}
 */
export function getSkinById(value) {
  if (!value) return null
  return SKIN_BY_ID.get(value) ?? null
}

/**
 * Map legacy `ootp-theme` values onto Normal skins.
 * @param {string | null | undefined} legacy
 * @returns {string | null}
 */
export function migrateLegacyTheme(legacy) {
  if (legacy === 'dark') return 'dark-normal'
  if (legacy === 'light') return 'light-normal'
  return null
}

/**
 * Resolve a stored / user-supplied value to a known skin id.
 * @param {string | null | undefined} value
 * @returns {string}
 */
export function resolveSkinId(value) {
  if (getSkinById(value)) return /** @type {string} */ (value)
  const migrated = migrateLegacyTheme(value)
  if (migrated) return migrated
  return DEFAULT_SKIN_ID
}

/**
 * @returns {string}
 */
export function readStoredSkinId() {
  try {
    const stored = localStorage.getItem(SKIN_STORAGE_KEY)
    if (stored && getSkinById(stored)) return stored

    const legacy = localStorage.getItem(LEGACY_THEME_STORAGE_KEY)
    const migrated = migrateLegacyTheme(legacy)
    if (migrated) {
      try {
        localStorage.setItem(SKIN_STORAGE_KEY, migrated)
      } catch {
        /* ignore */
      }
      return migrated
    }
  } catch {
    /* ignore */
  }
  return DEFAULT_SKIN_ID
}

/**
 * Apply skin to <html data-skin + data-theme> and persist.
 * `data-theme` stays light|dark for color-scheme / legacy CSS; `data-skin` is the pack id.
 * @param {string} skinId
 * @returns {string} resolved skin id
 */
export function applySkin(skinId) {
  const resolved = resolveSkinId(skinId)
  const skin = getSkinById(resolved) ?? getSkinById(DEFAULT_SKIN_ID)
  if (!skin) return DEFAULT_SKIN_ID

  if (typeof document !== 'undefined') {
    document.documentElement.dataset.skin = skin.id
    document.documentElement.dataset.theme = skin.colorScheme
  }

  try {
    localStorage.setItem(SKIN_STORAGE_KEY, skin.id)
    // Keep legacy key in sync so older FOUC snippets / bookmarks stay coherent.
    localStorage.setItem(LEGACY_THEME_STORAGE_KEY, skin.colorScheme)
  } catch {
    /* ignore */
  }

  return skin.id
}

/**
 * @param {string} currentSkinId
 * @returns {string}
 */
export function cycleSkin(currentSkinId) {
  const index = SKINS.findIndex((skin) => skin.id === resolveSkinId(currentSkinId))
  const next = SKINS[(index + 1) % SKINS.length]
  return applySkin(next.id)
}
