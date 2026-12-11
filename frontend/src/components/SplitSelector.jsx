/*
 * FILE GUIDE — SplitSelector.jsx
 * What this is: Dropdown plus previous/next buttons for one player split.
 * What the user sees: All, Home, Away, vs L, or vs R — one line at a time.
 * API endpoints: None. Parent writes the shared `split` query param.
 */

import { PLAYER_SPLIT_OPTIONS, resolvePlayerSplit, stepPlayerSplit } from '../lib/statFilters.js'

const selectClass =
  'rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none transition focus:border-cyan-400'

const buttonClass =
  'rounded-xl border border-slate-700 px-2.5 py-1.5 text-sm leading-none text-slate-100 transition hover:border-cyan-400 hover:text-cyan-100'

/**
 * Pick one split. Left/right wraps All → Home → Away → vs L → vs R.
 */
function SplitSelector({ value, onChange }) {
  const selected = resolvePlayerSplit(value)

  return (
    <div className="flex items-center gap-1" role="group" aria-label="Split">
      <button
        type="button"
        className={buttonClass}
        aria-label="Previous split"
        onClick={() => onChange(stepPlayerSplit(selected, -1))}
      >
        ‹
      </button>
      <select
        aria-label="Split"
        value={selected}
        onChange={(event) => onChange(event.target.value)}
        className={selectClass}
      >
        {PLAYER_SPLIT_OPTIONS.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      <button
        type="button"
        className={buttonClass}
        aria-label="Next split"
        onClick={() => onChange(stepPlayerSplit(selected, 1))}
      >
        ›
      </button>
    </div>
  )
}

export default SplitSelector
