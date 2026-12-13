/*
 * FILE GUIDE — faPreferenceCopy.test.js
 * What this is: Plain-language FA preference and current-contract copy (SIM-515).
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  describeCurrentContract,
  describeFaPreference,
  exactFaPreferenceLines,
  faWeightLabel,
  faWeightRows,
} from './faPreferenceCopy.js'

const BURLIN_PREFS = {
  weights: {
    hometown: 0.32340915755027255,
    money: 0.036897991802826983,
    years: 0.1176411745882584,
    aav: 0.08530043158297759,
    league_prestige: 0.2987673790267343,
    culture: 0.1379838654489302,
  },
  hard_nos: {
    min_prestige: 7,
    min_years: null,
    max_years: null,
    min_aav: null,
    max_aav: null,
    min_total: null,
    max_total: null,
    hometown_team: false,
    hometown_nation: false,
    home_region: false,
    no_location_change: false,
  },
  soft_nos: {
    min_prestige: 3,
    min_years: 1,
    max_years: 3,
    min_aav: 4500000,
    max_aav: null,
    min_total: null,
    max_total: null,
    hometown_team: false,
    hometown_nation: false,
    home_region: false,
    no_location_change: false,
  },
  location_care: false,
  preferred_team_ids: [],
  preferred_nation_ids: [],
  preferred_regions: [],
}

describe('faPreferenceCopy (SIM-515)', () => {
  it('keeps AAV capitalized in weight labels', () => {
    assert.equal(faWeightLabel('aav'), 'AAV')
    const rows = faWeightRows(BURLIN_PREFS)
    assert.equal(rows.find((row) => row.key === 'aav')?.label, 'AAV')
  })

  it('states Burlin year, AAV, and prestige prefs in plain terms', () => {
    const lines = exactFaPreferenceLines(BURLIN_PREFS)
    assert.ok(lines.some((line) => line.includes('prefers 1–3 years')))
    assert.ok(lines.some((line) => line.includes('4-year offer sits outside')))
    assert.ok(lines.some((line) => line.startsWith('AAV:') && line.includes('$4.5M')))
    assert.ok(lines.some((line) => line.includes('will not sign with a league below prestige 7')))
    assert.ok(lines.some((line) => /overall win% and trophy count/i.test(line)))
    assert.equal(lines.some((line) => /Location:/i.test(line)), false)
    assert.equal(lines.some((line) => /short vs long/i.test(line)), false)
  })

  it('maps a stored location ranking share onto Culture', () => {
    const rows = faWeightRows({
      ...BURLIN_PREFS,
      weights: {
        hometown: 0.2,
        money: 0.2,
        years: 0.1,
        aav: 0.1,
        league_prestige: 0.1,
        location: 0.3,
      },
    })
    assert.equal(rows.find((row) => row.key === 'culture')?.label, 'Culture')
    assert.equal(rows.find((row) => row.key === 'culture')?.value, 0.3)
    assert.equal(rows.some((row) => row.key === 'location'), false)
  })

  it('treats hard hometown flags as vetoes of the player geography (SIM-555)', () => {
    const hardTeam = exactFaPreferenceLines({
      ...BURLIN_PREFS,
      hard_nos: { ...BURLIN_PREFS.hard_nos, hometown_team: true },
    })
    const hardNation = exactFaPreferenceLines({
      ...BURLIN_PREFS,
      hard_nos: { ...BURLIN_PREFS.hard_nos, hometown_nation: true },
    })
    const hardRegion = exactFaPreferenceLines({
      ...BURLIN_PREFS,
      hard_nos: { ...BURLIN_PREFS.hard_nos, home_region: true },
    })
    assert.ok(hardTeam.some((line) => line === 'Hometown: will not sign with the hometown team.'))
    assert.ok(hardNation.some((line) => line === 'Hometown: will not sign with a club in the hometown nation.'))
    assert.ok(hardRegion.some((line) => line === 'Hometown: will not sign with a club in the home region.'))
    assert.equal(hardTeam.some((line) => /unless the club is the hometown team/i.test(line)), false)
    assert.equal(hardNation.some((line) => /outside the hometown nation/i.test(line)), false)
    assert.equal(hardRegion.some((line) => /outside the home region/i.test(line)), false)
  })

  it('treats soft hometown_nation as a dislike of hometown-nation clubs (SIM-555)', () => {
    const softNation = exactFaPreferenceLines({
      ...BURLIN_PREFS,
      soft_nos: { ...BURLIN_PREFS.soft_nos, hometown_nation: true },
    })
    const softTeam = exactFaPreferenceLines({
      ...BURLIN_PREFS,
      soft_nos: { ...BURLIN_PREFS.soft_nos, hometown_team: true },
    })
    const softRegion = exactFaPreferenceLines({
      ...BURLIN_PREFS,
      soft_nos: { ...BURLIN_PREFS.soft_nos, home_region: true },
    })
    assert.ok(softNation.some((line) => line === 'Hometown: less interested in clubs in the hometown nation.'))
    assert.ok(softTeam.some((line) => line === 'Hometown: less interested in the hometown team.'))
    assert.ok(softRegion.some((line) => line === 'Hometown: less interested in clubs in the home region.'))
    assert.equal(softNation.some((line) => /less interested outside the hometown nation/i.test(line)), false)
    assert.equal(softTeam.some((line) => /unless the club is the hometown team/i.test(line)), false)
    assert.equal(softRegion.some((line) => /outside the home region/i.test(line)), false)
  })

  it('summarizes ranking shares separately from the exact year preference', () => {
    const summary = describeFaPreference(BURLIN_PREFS, faWeightRows(BURLIN_PREFS))
    assert.match(summary, /Hometown and League prestige/)
    assert.match(summary, /prefers 1–3 years/)
    assert.equal(summary.includes('23%'), false)
  })

  it('describes an unsigned current contract without inventing terms', () => {
    const copy = describeCurrentContract({ status: 'unsigned' }, { player_status: 'free_agent', team_id: null })
    assert.equal(copy.headline, 'No current contract')
    assert.match(copy.detail, /Club offers/)
  })

  it('describes a stored signing with years and AAV', () => {
    const copy = describeCurrentContract(
      { status: 'signed', team_id: 1, team_name: 'New York', years: 4, aav: 8_000_000, total: 32_000_000, season: 2005 },
      { team_id: 1 },
    )
    assert.equal(copy.headline, '4yr · $8M AAV · $32M')
    assert.match(copy.detail, /New York/)
  })
})
