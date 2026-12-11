/*
 * FILE GUIDE — parkAdjustment.js
 * What this is: Client mirror of the simple home/road park scalar.
 * What the user sees: Park-adjusted OPS, ERA, and similar rates. Counting stats stay raw.
 */

const RATE_DIGITS = {
  avg: 3,
  obp: 3,
  slg: 3,
  ops: 3,
  woba: 3,
  babip: 3,
  iso: 3,
  era: 2,
  whip: 2,
  fip: 2,
  ra: 2,
}

const DIVIDE_INDEXES = ['ops_plus', 'wrc_plus', 'fip_minus']
const MULTIPLY_INDEXES = ['era_plus']

function roundTo(value, digits) {
  const factor = 10 ** digits
  return Math.round(value * factor) / factor
}

/**
 * Copy a stat row with run-environment rates adjusted by park_scalar.
 * Counting stats, strikeouts, and walks are unchanged. Neutral scalar is a no-op.
 */
export function withParkAdjustedStats(row, enabled) {
  if (!enabled || !row) {
    return row
  }
  const scalar = Number(row.park_scalar)
  if (!Number.isFinite(scalar) || scalar <= 0 || Math.abs(scalar - 1) < 1e-6) {
    return row
  }
  const next = { ...row }
  for (const [key, digits] of Object.entries(RATE_DIGITS)) {
    if (next[key] == null || next[key] === '') continue
    next[key] = roundTo(Number(next[key]) / scalar, digits)
  }
  for (const key of DIVIDE_INDEXES) {
    if (next[key] == null || next[key] === '') continue
    next[key] = Math.round(Number(next[key]) / scalar)
  }
  for (const key of MULTIPLY_INDEXES) {
    if (next[key] == null || next[key] === '') continue
    next[key] = Math.round(Number(next[key]) * scalar)
  }
  return next
}

export function parkAdjustedNumber(row, key, enabled) {
  return withParkAdjustedStats(row, enabled)?.[key]
}
