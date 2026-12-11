/*
 * FILE GUIDE — collapsePrefs.js
 * What this is: Collapse preference context and hooks.
 * What the user sees: Header toggle expands/collapses all panels on the page.
 * API endpoints: None; persisted in localStorage by CollapsePrefsProvider
 */
import { createContext, useContext, useState } from 'react'

import { initialSectionExpanded } from './authoringDensity.js'

export const CollapsePrefsContext = createContext({
  sectionsCollapsed: true,
  expandAllVersion: 0,
  setSectionsCollapsed: () => {},
})

/** Read the global collapse-all-sections preference from context. */
export function useCollapsePrefs() {
  return useContext(CollapsePrefsContext)
}

/** Whether new sections should start expanded (inverse of global collapse). */
export function useSectionDefaultExpanded() {
  const { sectionsCollapsed } = useCollapsePrefs()
  return !sectionsCollapsed
}

/**
 * Local expand state for a collapsible section, synced with expand/collapse-all.
 */
export function useCollapsibleExpanded(defaultExpanded, options = {}) {
  const followExpandAll = options.followExpandAll !== false
  const { sectionsCollapsed, expandAllVersion } = useCollapsePrefs()
  const [expanded, setExpanded] = useState(() =>
    initialSectionExpanded({
      followExpandAll,
      defaultExpanded,
      sectionsCollapsed,
    }),
  )
  const [syncedVersion, setSyncedVersion] = useState(expandAllVersion)

  if (followExpandAll && expandAllVersion !== syncedVersion) {
    setSyncedVersion(expandAllVersion)
    setExpanded(!sectionsCollapsed)
  }

  return [expanded, setExpanded]
}