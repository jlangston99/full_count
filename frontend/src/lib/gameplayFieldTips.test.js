/*
 * FILE GUIDE — gameplayFieldTips.test.js
 * What this is: Copy inventory checks for SIM-551 abbreviation tips.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  BOX_SCORE_BATTING_ABBR_TIPS,
  BOX_SCORE_PITCHING_ABBR_TIPS,
  BRACKET_TIPS,
  CALENDAR_TIPS,
  POOL_STANDINGS_ABBR_TIPS,
  RESULTS_TIPS,
  STANDINGS_ABBR_TIPS,
  STANDINGS_TIPS,
} from './gameplayFieldTips.js'

function assertTip(text, snippet) {
  assert.equal(typeof text, 'string')
  assert.ok(text.trim().length > 0)
  if (snippet) {
    assert.match(text, snippet)
  }
}

describe('SIM-551 gameplay abbreviation tips', () => {
  it('explains standings GB / R / RA / RDiff and power columns', () => {
    assertTip(STANDINGS_TIPS.gamesBack, /games behind/i)
    assertTip(STANDINGS_TIPS.runs, /runs scored/i)
    assertTip(STANDINGS_TIPS.runsAllowed, /runs allowed/i)
    assertTip(STANDINGS_TIPS.runDiff, /differential/i)
    assertTip(STANDINGS_TIPS.power, /Elo/)
    assertTip(STANDINGS_TIPS.powerRank, /rank/i)
    const labels = STANDINGS_ABBR_TIPS.map((item) => item.label)
    for (const label of ['GB', 'R', 'RA', 'RDiff', 'Power', 'Pwr#']) {
      assert.ok(labels.includes(label), `missing standings tip for ${label}`)
    }
  })

  it('explains bracket seeds, TBD, and series shorthand', () => {
    assertTip(BRACKET_TIPS.seeds, /seed/i)
    assertTip(BRACKET_TIPS.tbd, /determined/i)
    assertTip(BRACKET_TIPS.seriesLength, /FT4/)
    assertTip(BRACKET_TIPS.gameColumns, /G1/)
    assertTip(BRACKET_TIPS.losses, /parentheses/i)
  })

  it('explains calendar Confirm vs moving a slot, and the current event', () => {
    assertTip(CALENDAR_TIPS.confirm, /Confirm offseason/)
    assertTip(CALENDAR_TIPS.confirm, /slot/i)
    assertTip(CALENDAR_TIPS.position, /reorders/i)
    assertTip(CALENDAR_TIPS.current, /highlighted/i)
  })

  it('tips only remaining opaque results abbreviations', () => {
    assertTip(RESULTS_TIPS.hbp, /Hit by pitch/)
    assertTip(RESULTS_TIPS.gidp, /double play/i)
    assertTip(RESULTS_TIPS.irs, /Inherited/)
    assertTip(RESULTS_TIPS.count, /Balls and strikes/)
    assert.ok(BOX_SCORE_BATTING_ABBR_TIPS.some((item) => item.label === 'HBP'))
    assert.ok(BOX_SCORE_PITCHING_ABBR_TIPS.some((item) => item.label === 'IRS'))
    assert.ok(POOL_STANDINGS_ABBR_TIPS.some((item) => item.label === 'RD'))
  })
})
