/*
 * FILE GUIDE — cityText.js
 * What this is: Shared semantic role for city/location text (SIM-513).
 * What the user sees: City names stay readable and distinct from club nicknames.
 * API endpoints: None
 */

/** Utility class mapped to --city-text, with a brand-surface override. */
export const CITY_TEXT_CLASS = 'text-city'

/** CSS custom property brand rows/panels may set for readable city text. */
export const CITY_TEXT_BRAND_VAR = '--brand-city-text'

/**
 * Compose the shared city-text class with optional layout utilities.
 */
export function cityTextClassName(...classNames) {
  return [CITY_TEXT_CLASS, ...classNames.flat().filter(Boolean)].join(' ')
}