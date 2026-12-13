/*
 * FILE GUIDE — tournamentFieldTips.test.js
 * What this is: Copy inventory checks for SIM-372 Create/Edit Tournament HelpTips.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { CREATE_TOURNAMENT_TIPS, EDIT_TOURNAMENT_TIPS } from './tournamentFieldTips.js'

function assertTip(text, snippet) {
  assert.equal(typeof text, 'string')
  assert.ok(text.trim().length > 0)
  assert.ok(text.length <= 520, 'tournament tips should stay short')
  if (snippet) {
    assert.match(text, snippet)
  }
}

describe('SIM-372 tournament field tips', () => {
  it('lists tournament type, team source, and age-band options', () => {
    assertTip(CREATE_TOURNAMENT_TIPS.type, /Postseason I/)
    assertTip(CREATE_TOURNAMENT_TIPS.type, /GAC/)
    assertTip(CREATE_TOURNAMENT_TIPS.teamSourceUnlocked, /Club teams/)
    assertTip(CREATE_TOURNAMENT_TIPS.ageBand, /U18/)
    assert.equal(EDIT_TOURNAMENT_TIPS.type, CREATE_TOURNAMENT_TIPS.type)
  })

  it('lists stage format, advancement, and berth options', () => {
    assertTip(CREATE_TOURNAMENT_TIPS.stageFormat, /Swiss Race/)
    assertTip(CREATE_TOURNAMENT_TIPS.stageFormat, /Triple Elimination/)
    assertTip(CREATE_TOURNAMENT_TIPS.advancementType, /race_qualified/)
    assertTip(CREATE_TOURNAMENT_TIPS.berthType, /user_assigned/)
    assertTip(CREATE_TOURNAMENT_TIPS.advancementSpots, /top two/)
    assert.equal(EDIT_TOURNAMENT_TIPS.stageFormat, CREATE_TOURNAMENT_TIPS.stageFormat)
  })
})
