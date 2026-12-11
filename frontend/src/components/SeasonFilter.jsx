/*
 * FILE GUIDE — SeasonFilter.jsx
 * What this is: A dropdown to pick which baseball season year to view.
 * What the user sees: A season selector (e.g. 2000, 2001) on standings, calendar, and history pages.
 * API endpoints: None directly; parent passes years from /api/season/years or similar.
 */

// --- Section: Constants ---
const selectClassName =
  'rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none transition focus:border-cyan-400'

// --- Section: Season dropdown ---
/**
 * Render a <select> of available years. Calls onChange with the numeric year when the user picks one.
 */
function SeasonFilter({ season, years, onChange }) {
  return (
    <select
      value={season}
      onChange={(event) => onChange(Number(event.target.value))}
      className={selectClassName}
      aria-label="Season"
    >
      {(years || []).map((year) => (
        <option key={year} value={year}>
          {year}
        </option>
      ))}
    </select>
  )
}

export default SeasonFilter
