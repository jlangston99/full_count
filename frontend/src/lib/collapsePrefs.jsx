/*
 * FILE GUIDE — collapsePrefs.jsx
 * What this is: React provider for the global collapse-all-sections preference.
 * What the user sees: Header toggle expands/collapses all panels on the page.
 * API endpoints: None; persisted in localStorage
 */
import { useCallback, useEffect, useMemo, useState } from 'react'

import { CollapsePrefsContext } from './collapsePrefs.js'

const STORAGE_KEY = 'ootp-sections-collapsed'

function readSectionsCollapsed() {
  try {
    const stored = localStorage.getItem(STORAGE_KEY)
    if (stored === '0') {
      return false
    }
    if (stored === '1') {
      return true
    }
  } catch {
    // ignore storage errors
  }
  return true
}

/** Provide collapse preference state to the whole app. */
export function CollapsePrefsProvider({ children }) {
  const [sectionsCollapsed, setSectionsCollapsedState] = useState(() => readSectionsCollapsed())
  const [expandAllVersion, setExpandAllVersion] = useState(0)

  const setSectionsCollapsed = useCallback((updater) => {
    setSectionsCollapsedState((previous) => {
      const next = typeof updater === 'function' ? updater(previous) : updater
      if (next !== previous) {
        setExpandAllVersion((version) => version + 1)
      }
      return next
    })
  }, [])

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, sectionsCollapsed ? '1' : '0')
    } catch {
      // ignore storage errors
    }
  }, [sectionsCollapsed])

  const value = useMemo(
    () => ({ sectionsCollapsed, expandAllVersion, setSectionsCollapsed }),
    [expandAllVersion, sectionsCollapsed, setSectionsCollapsed],
  )

  return <CollapsePrefsContext.Provider value={value}>{children}</CollapsePrefsContext.Provider>
}