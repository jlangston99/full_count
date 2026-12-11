/*
 * FILE GUIDE — useDebouncedValue.js
 * What this is: A tiny React hook that waits before updating a value (used for search boxes).
 * What the user sees: Smoother filtering — the list does not refetch on every keystroke.
 * API endpoints: None; consumers pass debounced values into their own fetch logic.
 */
// --- Section: Imports ---
import { useEffect, useState } from 'react'

// --- Section: Debounced value hook ---
/**
 * Return a copy of `value` that only updates after the user stops changing it for `delayMs`.
 * Plain: typing "yankees" triggers one update after 300ms idle, not seven separate updates.
 */
export function useDebouncedValue(value, delayMs = 300) {
  const [debounced, setDebounced] = useState(value)

  useEffect(() => {
    // Plain: reset the timer whenever value or delay changes
    const id = globalThis.setTimeout(() => setDebounced(value), delayMs)
    return () => globalThis.clearTimeout(id)
  }, [value, delayMs])

  return debounced
}
