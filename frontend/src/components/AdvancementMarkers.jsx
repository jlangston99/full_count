/*
 * FILE GUIDE — AdvancementMarkers.jsx
 * What this is: Playoff/qualifier spot markers for standings and pool tables.
 * What the user sees: Club-name “— X” / “— WC” legends (standings) or pool superscripts.
 * API endpoints: None
 */

import { resolveAllSpotMarkers, resolveSpotMarker } from '../lib/standings.js'

// --- Section: Constants ---
const MARKER_LABELS = {
  z: 'Table/group leader',
  y: 'Subleague leader',
  x: 'Division winner',
  v: 'Qualifier spot',
  wc: 'Wildcard',
}

const SPOT_MARKER_LABELS = {
  X: 'Playoff / division spot',
  WC: 'Wildcard',
  P: 'Promotion',
  R: 'Relegation',
}

/**
 * React component: Advancement Markers (pool / legacy superscript style).
 */
function AdvancementMarkers({ markers = [] }) {
  if (!markers?.length) {
    return null
  }

  return (
    <span className="ml-1 inline-flex items-start gap-0.5" aria-label={`Advancement: ${markers.join(', ')}`}>
      {markers.map((marker) => (
        <sup
          key={marker}
          className="text-[10px] font-bold uppercase leading-none text-link"
          title={MARKER_LABELS[marker] || marker}
        >
          {marker}
        </sup>
      ))}
    </span>
  )
}

/**
 * React component: Advancement Marker Legend (pool superscript style).
 */
export function AdvancementMarkerLegend({ rows = [] }) {
  const present = new Set()
  for (const row of rows) {
    for (const marker of row.advancement_markers || []) {
      present.add(marker)
    }
  }
  if (!present.size) {
    return null
  }

  const ordered = ['z', 'y', 'x', 'v', 'wc'].filter((marker) => present.has(marker))
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-muted">
      {ordered.map((marker) => (
        <span key={marker}>
          <sup className="mr-1 font-bold uppercase text-link">{marker}</sup>
          {MARKER_LABELS[marker]}
        </span>
      ))}
    </div>
  )
}

/**
 * Legend for standings club-name spot suffixes (— X / — WC), same color as labels.
 */
export function SpotMarkerLegend({ rows = [] }) {
  const present = new Set()
  for (const row of rows) {
    for (const marker of resolveAllSpotMarkers(row)) {
      present.add(marker)
    }
  }
  if (!present.size) {
    return null
  }

  const ordered = ['X', 'WC', 'P', 'R'].filter((marker) => present.has(marker))
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-muted">
      {ordered.map((marker) => (
        <span key={marker}>
          <span className="mr-1 font-bold">— {marker}</span>
          {SPOT_MARKER_LABELS[marker]}
        </span>
      ))}
    </div>
  )
}

export { resolveSpotMarker }
export default AdvancementMarkers
