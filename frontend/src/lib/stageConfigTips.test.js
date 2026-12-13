/*
 * FILE GUIDE — stageConfigTips.test.js
 * What this is: Copy inventory checks for SIM-372 stage-config HelpTips.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { STAGE_CONFIG_TIPS } from './stageConfigTips.js'

function assertTip(text, snippet) {
  assert.equal(typeof text, 'string')
  assert.ok(text.trim().length > 0)
  assert.ok(text.length <= 420, 'stage-config tips should stay short')
  if (snippet) {
    assert.match(text, snippet)
  }
}

describe('SIM-372 stage config tips', () => {
  it('explains play-in, split seeds, and path options with an example', () => {
    assertTip(STAGE_CONFIG_TIPS.playInByes, /4 byes/)
    assertTip(STAGE_CONFIG_TIPS.winnersSeeds, /seeds 1–8/)
    assertTip(STAGE_CONFIG_TIPS.pairing, /Cross-group play-in/)
    assertTip(STAGE_CONFIG_TIPS.entryPath, /Middle \(L1\)/)
    assertTip(STAGE_CONFIG_TIPS.independentBracketCount, /16/)
  })

  it('lists seeding, pool placement, and pairing-mode options', () => {
    assertTip(STAGE_CONFIG_TIPS.seedingInitial, /National ranking/)
    assertTip(STAGE_CONFIG_TIPS.seedingInitial, /Split bracket/)
    assertTip(STAGE_CONFIG_TIPS.poolPlacement, /Pool partners/)
    assertTip(STAGE_CONFIG_TIPS.pairingMode, /Fixed bracket paths/)
    assertTip(STAGE_CONFIG_TIPS.homeAdvantage, /Division winner/)
    assertTip(STAGE_CONFIG_TIPS.divisionalMatchups, /Encourage/)
  })

  it('gives pool and Swiss examples without empty copy', () => {
    assertTip(STAGE_CONFIG_TIPS.gamesPerPair, /home-and-home/)
    assertTip(STAGE_CONFIG_TIPS.winsToAdvance, /4/)
    assertTip(STAGE_CONFIG_TIPS.swissRounds, /5/)
    for (const [key, text] of Object.entries(STAGE_CONFIG_TIPS)) {
      assertTip(text)
      assert.ok(key)
    }
  })
})
