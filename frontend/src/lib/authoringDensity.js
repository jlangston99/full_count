/*
 * FILE GUIDE — authoringDensity.js
 * What this is: Pure rules for compact authoring sections.
 * What the user sees: Advanced blocks stay closed until opened, even if Expand Sections is on.
 * API endpoints: None
 */

/**
 * Whether a collapsible section starts open.
 * Advanced blocks pass followExpandAll false so expand-all leaves them closed.
 */
export function initialSectionExpanded({
  followExpandAll = true,
  defaultExpanded,
  sectionsCollapsed = true,
} = {}) {
  if (!followExpandAll) {
    return Boolean(defaultExpanded)
  }
  if (defaultExpanded !== undefined && defaultExpanded !== null) {
    return Boolean(defaultExpanded)
  }
  return !sectionsCollapsed
}
