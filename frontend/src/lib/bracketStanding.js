/*
 * FILE GUIDE — bracketStanding.js
 * What this is: Badge labels for bracket entrant cards (SIM-403 / SIM-427).
 * What the user sees: CHAMPION / ALIVE / WINNERS / MIDDLE / LOSERS / ELIMINATED on EntrantGrid.
 */

/**
 * Standing badge for a bracket stage entrant.
 *
 * Classic single-elim reserves CHAMPION for the crowned winner and ALIVE for
 * non-eliminated teams mid-series. Double/triple elim keep WINNERS for anyone
 * still alive so those panels stay unchanged.
 *
 * Multi-elim display tiers (SIM-427 Option A):
 * - TE: 0→WINNERS, 1→MIDDLE, 2→LOSERS, 3→ELIMINATED
 * - DE: 0→WINNERS, 1→LOSERS (yellow via EntrantGrid), 2→ELIMINATED
 *   DE keeps the LOSERS label for its single drop lane (no MIDDLE badge).
 */
export function bracketStanding(entry, stageFormat, stageStatus) {
  const status = String(entry?.status || '').toLowerCase()
  const isClassicSingleElim = stageFormat === 'single_elim'

  if (status === 'champion') {
    return isClassicSingleElim ? 'CHAMPION' : 'WINNERS'
  }
  if (status === 'advanced') {
    // Team moved on to a later stage (play-in winner, pool qualifier).
    return 'ADVANCED'
  }

  const lossLimit = stageFormat === 'triple_elim' ? 3 : stageFormat === 'double_elim' ? 2 : null

  if (lossLimit !== null) {
    const losses = typeof entry?.bracket_losses === 'number' ? entry.bracket_losses : null
    const stageComplete = stageStatus === 'complete'

    // While the bracket is running, recorded losses are the source of truth.
    // The status field can go stale after bracket repairs, so trusting it here
    // would show eliminations that have not actually happened.
    if (losses !== null && !stageComplete) {
      if (losses >= lossLimit) {
        return 'ELIMINATED'
      }
      if (lossLimit === 3 && losses === 2) {
        return 'LOSERS'
      }
      if (losses >= 1) {
        // TE 1-loss → MIDDLE; DE 1-loss → LOSERS (display name for the only drop lane).
        return lossLimit === 3 ? 'MIDDLE' : 'LOSERS'
      }
      return 'WINNERS'
    }

    if (status === 'eliminated' || (losses !== null && losses >= lossLimit)) {
      return 'ELIMINATED'
    }
    if (losses !== null) {
      if (lossLimit === 3 && losses === 2) {
        return 'LOSERS'
      }
      if (losses === 1) {
        return lossLimit === 3 ? 'MIDDLE' : 'LOSERS'
      }
    }
    return 'WINNERS'
  }

  if (status === 'eliminated') {
    return 'ELIMINATED'
  }

  if (isClassicSingleElim) {
    return 'ALIVE'
  }

  return 'WINNERS'
}
