/*
 * FILE GUIDE — eventLogo.js
 * What this is: Resolve an event mark by name when its payload has no logo.
 * What the user sees: Header context switcher uses the tournament's real mark
 *   instead of a generic initial tile (SIM-489).
 * API endpoints: GET /api/logos/resolve (folder/name/abbreviation)
 */

/**
 * Backend logo resolver URL for an event. Returns null without a usable name.
 */
export function buildEventLogoResolvePath({ folder = 'tournaments', name, abbreviation } = {}) {
  const cleanedName = String(name || '').trim()
  if (!cleanedName) {
    return null
  }
  const params = new URLSearchParams({ folder, name: cleanedName })
  const cleanedAbbr = String(abbreviation || '').trim()
  if (cleanedAbbr) {
    params.set('abbreviation', cleanedAbbr)
  }
  return `/api/logos/resolve?${params.toString()}`
}

/**
 * Merge a /api/logos/resolve payload into a header entity.
 * Leaves the original entity untouched when the resolver found nothing.
 */
export function mergeEventLogoPayload(entity, payload) {
  if (!entity || !payload) {
    return entity
  }
  const variants =
    payload.variants && typeof payload.variants === 'object' ? payload.variants : {}
  const logoPath = payload.logo_path || variants.main || null
  const variantPaths = Object.values(variants).filter(Boolean)
  if (!logoPath && !variantPaths.length) {
    return entity
  }
  return {
    ...entity,
    logo_path: logoPath || entity.logo_path || null,
    logo_paths: variantPaths.length ? variants : { main: logoPath },
    logo_missing: false,
    color_primary: payload.color_primary || entity.color_primary,
    color_secondary: payload.color_secondary || entity.color_secondary,
  }
}