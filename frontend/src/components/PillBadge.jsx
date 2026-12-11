/*
 * FILE GUIDE — PillBadge.jsx
 * What this is: Small colored status pill for phases and states.
 * What the user sees: Status chips on headers and tables.
 * API endpoints: None
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import CityText from './CityText.jsx'
import { statusLabel } from '../lib/format.js'


// --- Section: Constants ---
const TONES = {
  default: 'border-rule bg-paper-deep text-ink',
  accent: 'border-link/30 bg-paper-deep text-link',
  success: 'border-success/30 bg-success-soft text-success',
  warning: 'border-warning/30 bg-warning-soft text-warning',
  danger: 'border-danger/30 bg-danger-soft text-danger',
}

/**
 * Pick a badge color tone from a status string like final or pending.
 */
function pickTone(value) {
  const normalized = String(value || '').toLowerCase()

  if (['complete', 'final', 'confirmed', 'active', 'advanced', 'champion', 'in_progress', 'in'].includes(normalized)) {
    return 'success'
  }
  if (['pending', 'upcoming', 'scheduled', 'backfilled'].includes(normalized)) {
    return 'warning'
  }
  if (['eliminated', 'cancelled'].includes(normalized)) {
    return 'danger'
  }

  return 'default'
}

/**
 * Render a small labeled status pill with automatic or forced color tone.
 * Optional `to` makes the whole pill a React Router link.
 */
function PillBadge({ label, value, tone = null, to = null, city = false }) {
  const badgeTone = tone || pickTone(value)
  const inner = (
    <>
      {label ? <span className="text-ink-faint">{label}</span> : null}
      {city ? <CityText>{statusLabel(value)}</CityText> : <span className="text-current">{statusLabel(value)}</span>}
    </>
  )
  const className = `inline-flex items-center gap-2 border px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.18em] ${TONES[badgeTone] || TONES.default}`

  if (to) {
    return (
      <Link
        to={to}
        className={`${className} transition hover:border-link/50`}
        title={`Open ${statusLabel(value)}`}
      >
        {inner}
      </Link>
    )
  }

  return <span className={className}>{inner}</span>
}

export default PillBadge
