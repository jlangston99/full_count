/*
 * FILE GUIDE — regionListSort.js
 * What this is: Sort helpers for the Regions list/edit page (SIM-152).
 * What the user sees: Existing-regions list ordered A–Z or by nation count.
 * API endpoints: None; sorts GET /api/regions/custom rows in the UI.
 */

export const REGION_LIST_SORT_AZ = 'az'
export const REGION_LIST_SORT_SIZE = 'size'

/**
 * Sort editable regions by name (A–Z) or by nation-count (largest first).
 */
export function sortRegionsList(regions, mode = REGION_LIST_SORT_AZ) {
  const rows = [...(regions || [])]
  if (mode === REGION_LIST_SORT_SIZE) {
    rows.sort((left, right) => {
      const sizeDelta = (right.nation_names || []).length - (left.nation_names || []).length
      if (sizeDelta !== 0) return sizeDelta
      return String(left.name || '').localeCompare(String(right.name || ''))
    })
    return rows
  }
  rows.sort((left, right) => String(left.name || '').localeCompare(String(right.name || '')))
  return rows
}
