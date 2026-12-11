/*
 * FILE GUIDE — scoutScale.js
 * What this is: 20–80 scouting-scale helpers for tool bars and the career curve.
 * What the user sees: A tool at 50 fills halfway between 20 and 80, not 50% of a 0–100 bar.
 * API endpoints: None.
 */

export const SCOUT_MIN = 20
export const SCOUT_MAX = 80

/**
 * Map a 20–80 grade onto a 0–100% bar. Values outside clamp to the edges.
 */
export function scoutBarPct(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) {
    return 0
  }
  return Math.max(0, Math.min(100, ((n - SCOUT_MIN) / (SCOUT_MAX - SCOUT_MIN)) * 100))
}

/**
 * Ceiling for one tool: per-tool potential, else overall potential.
 */
export function potentialForTool(key, skillPot, overallPotential) {
  if (key === 'overall' && overallPotential != null && overallPotential !== '') {
    const overall = Number(overallPotential)
    if (Number.isFinite(overall)) {
      return overall
    }
  }
  if (skillPot && skillPot[key] != null && skillPot[key] !== '') {
    const tool = Number(skillPot[key])
    if (Number.isFinite(tool)) {
      return tool
    }
  }
  if (overallPotential != null && overallPotential !== '') {
    const fallback = Number(overallPotential)
    if (Number.isFinite(fallback)) {
      return fallback
    }
  }
  return null
}
