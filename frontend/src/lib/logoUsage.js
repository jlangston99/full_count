/*
 * FILE GUIDE — logoUsage.js
 * What this is: Per-frame logo variant tracking to avoid duplicate images on one screen.
 * What the user sees: Varied logo sizes when many teams appear together.
 * API endpoints: None
 */
// --- Section: Imports ---
import { buildLogoAttemptChain, getEntityLogoKey, getMainLogoPath, pickLogoPath } from './format.js'

let frameUsage = new Map()

/**
 * Clear the per-frame map of which logo variants were used.
 */
export function resetLogoUsageFrame() {
  frameUsage = new Map()
}

/**
 * Describe available logo variants for a team/nation/league/tournament header strip.
 */
const VARIANT_SLOT_ORDER = [
  'main',
  'home',
  'away',
  'small',
  'small_home',
  'small_away',
  'insig',
  'insig_home',
  'insig_away',
  'wordmark',
  'wordmark_home',
  'wordmark_away',
  'alt',
  'alt_home',
  'alt_away',
  'throwback',
  'throwback_home',
  'throwback_away',
]

export function listLogoVariantSlots(entity) {
  const paths = entity?.logo_paths || {}
  const ordered = VARIANT_SLOT_ORDER.map((key) => ({
    key,
    path: key === 'main' ? paths.main || entity?.logo_path : paths[key],
    size: key === 'main' ? 'lg' : 'md',
    shape: key === 'main' ? 'rounded-[1.6rem]' : 'rounded-xl',
  }))
  const known = new Set(VARIANT_SLOT_ORDER)
  for (const [key, path] of Object.entries(paths)) {
    if (!known.has(key) && path) {
      ordered.push({ key, path, size: 'md', shape: 'rounded-xl' })
    }
  }
  const seen = new Set()
  return ordered.filter((slot) => {
    if (!slot.path || seen.has(slot.path)) {
      return false
    }
    seen.add(slot.path)
    return true
  })
}

/**
 * Pick a logo path not yet used this frame for this entity.
 */
export function claimEntityLogoPath(entity, size, explicitPath = null) {
  if (explicitPath) {
    return explicitPath
  }

  const variantPaths = Object.values(entity?.logo_paths || {}).filter(Boolean)
  if (entity?.logo_path && variantPaths.includes(entity.logo_path)) {
    return entity.logo_path
  }

  const mainPath = getMainLogoPath(entity)
  const key = getEntityLogoKey(entity)

  if (!key) {
    return pickLogoPath(entity, size) || mainPath
  }

  const used = frameUsage.get(key) || new Set()
  let path = pickLogoPath(entity, size, { exclude: used })

  // Prefer a distinct variant when one exists, but never leave the badge empty.
  if (!path) {
    path = pickLogoPath(entity, size) || mainPath
  }

  if (path) {
    frameUsage.set(key, new Set([...used, path]))
  }

  return path || mainPath
}

export { buildLogoAttemptChain }
