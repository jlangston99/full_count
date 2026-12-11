/*
 * FILE GUIDE — chartAxes.js
 * What this is: Pure helpers + shared class strings for the quiet "Elo / Rank" chart look
 *   (SIM-435). Used by EloHistoryChart and SeasonTimelineChart so both stay visually identical.
 * What the user sees: Nothing directly; drives axis ticks and chart frame styling.
 * API endpoints: None.
 */

export const CHART_FRAME_CLASS = 'h-auto w-full max-w-none border border-rule bg-paper-deep'
export const CHART_EMPTY_CLASS =
  'flex aspect-[720/320] w-full items-center justify-center border border-dashed border-rule-strong bg-paper-deep/40 text-xs text-ink-faint'

/** Axis / tick text size shared by every chart in the Elo family. */
export const CHART_FONT_SIZE = 10
/** Default line thickness (Elo look). */
export const CHART_LINE_WIDTH = 2.25

/**
 * Round a min/max pair out to "nice" tick values.
 */
export function niceScale(min, max, tickCount = 5) {
  if (min === max) {
    const pad = Math.max(5, Math.abs(min) * 0.05 || 10)
    return { min: min - pad, max: max + pad, ticks: [min - pad, min, min + pad] }
  }

  const span = max - min
  const rawStep = span / Math.max(1, tickCount - 1)
  const magnitude = 10 ** Math.floor(Math.log10(rawStep))
  const normalized = rawStep / magnitude
  let step
  if (normalized <= 1) {
    step = magnitude
  } else if (normalized <= 2) {
    step = 2 * magnitude
  } else if (normalized <= 5) {
    step = 5 * magnitude
  } else {
    step = 10 * magnitude
  }

  const niceMin = Math.floor(min / step) * step
  const niceMax = Math.ceil(max / step) * step
  const ticks = []
  for (let value = niceMin; value <= niceMax + step * 0.001; value += step) {
    ticks.push(Number(value.toFixed(6)))
  }
  return { min: niceMin, max: niceMax, ticks }
}

/**
 * Format a numeric axis tick with optional decimals / prefix / suffix.
 */
export function formatTick(value, { decimals = 0, prefix = '', suffix = '' } = {}) {
  const rounded = decimals > 0 ? value.toFixed(decimals) : Math.round(value).toString()
  return `${prefix}${rounded}${suffix}`
}

/**
 * Map a value onto the vertical pixel axis for a padded chart box.
 */
export function yForScale(value, scale, { top, innerHeight, higherIsBetter = true, minSpan = 1e-6 }) {
  const span = Math.max(minSpan, scale.max - scale.min)
  const ratio = (value - scale.min) / span
  if (higherIsBetter) {
    return top + innerHeight - ratio * innerHeight
  }
  return top + ratio * innerHeight
}
