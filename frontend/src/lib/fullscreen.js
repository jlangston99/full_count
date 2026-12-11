/*
 * FILE GUIDE — fullscreen.js
 * What this is: Thin Fullscreen API helpers for the app chrome control.
 * What the user sees: Enter / Exit fullscreen from Settings (sticky preference).
 * API endpoints: none (browser document fullscreen).
 */

const PREFER_FULLSCREEN_KEY = 'ootp-prefer-fullscreen'

/**
 * True when the document is currently in fullscreen mode.
 */
export function isDocumentFullscreen(doc = typeof document !== 'undefined' ? document : null) {
  return Boolean(doc?.fullscreenElement)
}

/**
 * Sticky preference: reopen in fullscreen after reload when the user opted in.
 */
export function readPreferFullscreen() {
  try {
    return localStorage.getItem(PREFER_FULLSCREEN_KEY) === '1'
  } catch {
    return false
  }
}

export function writePreferFullscreen(enabled) {
  try {
    localStorage.setItem(PREFER_FULLSCREEN_KEY, enabled ? '1' : '0')
  } catch {
    // ignore
  }
}

/**
 * Enter or exit document fullscreen on the root element.
 */
export async function toggleDocumentFullscreen(
  doc = typeof document !== 'undefined' ? document : null,
) {
  if (!doc?.documentElement) {
    return false
  }
  if (doc.fullscreenElement) {
    if (typeof doc.exitFullscreen === 'function') {
      await doc.exitFullscreen()
    }
    return false
  }
  if (typeof doc.documentElement.requestFullscreen === 'function') {
    await doc.documentElement.requestFullscreen()
    return true
  }
  throw new Error('Fullscreen is not supported in this browser.')
}
