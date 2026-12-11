/*
 * FILE GUIDE — YearMultiSelect.jsx
 * What this is: Compact multi-select dropdown for season years.
 * What the user sees: A "Years" control that opens a checklist instead of a long inline list.
 * API endpoints: None
 */

import { useEffect, useId, useRef, useState } from 'react'

const triggerClass =
  'rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none transition focus:border-cyan-400'

/**
 * Dropdown multi-select for season years (newest first).
 */
function YearMultiSelect({ years = [], selected = [], onChange }) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef(null)
  const listId = useId()

  useEffect(() => {
    if (!open) {
      return undefined
    }
    function handlePointer(event) {
      if (rootRef.current && !rootRef.current.contains(event.target)) {
        setOpen(false)
      }
    }
    function handleKey(event) {
      if (event.key === 'Escape') {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handlePointer)
    document.addEventListener('keydown', handleKey)
    return () => {
      document.removeEventListener('mousedown', handlePointer)
      document.removeEventListener('keydown', handleKey)
    }
  }, [open])

  const selectedSet = new Set(selected)
  const label =
    selected.length === 0
      ? 'Years'
      : selected.length === 1
        ? String(selected[0])
        : `${selected.length} years`

  function toggleYear(year) {
    const next = selectedSet.has(year)
      ? selected.filter((value) => value !== year)
      : [...selected, year].sort((a, b) => b - a)
    onChange(next)
  }

  function selectAll() {
    onChange([...years].sort((a, b) => b - a))
  }

  function clearAll() {
    onChange([])
  }

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        className={`${triggerClass} min-w-[8.5rem] text-left`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((value) => !value)}
      >
        {label}
      </button>
      {open ? (
        <div
          id={listId}
          role="listbox"
          aria-multiselectable="true"
          className="absolute left-0 z-30 mt-2 max-h-64 min-w-[11rem] overflow-y-auto rounded-xl border border-slate-700 bg-slate-950 p-2 shadow-xl"
        >
          {years.length === 0 ? (
            <p className="px-2 py-1 text-xs text-slate-500">No seasons yet.</p>
          ) : (
            <>
              <div className="mb-1 flex items-center gap-2 border-b border-slate-800 px-2 pb-2">
                <button
                  type="button"
                  onClick={selectAll}
                  className="text-[11px] font-medium uppercase tracking-[0.14em] text-cyan-300 transition hover:text-cyan-100"
                >
                  Select All
                </button>
                <span className="text-slate-700">·</span>
                <button
                  type="button"
                  onClick={clearAll}
                  className="text-[11px] font-medium uppercase tracking-[0.14em] text-slate-400 transition hover:text-slate-200"
                >
                  Clear All
                </button>
              </div>
              {years.map((year) => {
                const checked = selectedSet.has(year)
                return (
                  <label
                    key={year}
                    className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-slate-200 hover:bg-slate-800/80"
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleYear(year)}
                      className="rounded border-slate-600 bg-slate-900 text-cyan-400 focus:ring-cyan-400"
                    />
                    {year}
                  </label>
                )
              })}
            </>
          )}
        </div>
      ) : null}
    </div>
  )
}

export default YearMultiSelect
