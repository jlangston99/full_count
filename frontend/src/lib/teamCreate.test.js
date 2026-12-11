/*
 * FILE GUIDE — teamCreate.test.js
 * What this is: Unit tests for Add Team country default and required fields.
 * What the user sees: N/A.
 * API endpoints: None.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  buildCreateTeamPayload,
  defaultCountryForLeagueRegion,
  formFromTeamClone,
  leagueLockedCreatePath,
  leaguePageAfterCreate,
  lockedLeagueIdFromSearch,
  validateCreateTeamForm,
} from './teamCreate.js'

const regions = [
  { name: 'Europe', kind: 'region' },
  { name: 'Japan', kind: 'country' },
]

describe('defaultCountryForLeagueRegion', () => {
  it('uses a country region as the club country', () => {
    assert.equal(defaultCountryForLeagueRegion('Japan', { regions }), 'Japan')
  })

  it('asks for a country when the region has many nations', () => {
    assert.equal(
      defaultCountryForLeagueRegion('Europe', {
        regions,
        customRegions: [{ name: 'Europe', nation_names: ['France', 'Spain'] }],
      }),
      null,
    )
  })

  it('uses the only nation in a custom region', () => {
    assert.equal(
      defaultCountryForLeagueRegion('Island Circuit', {
        regions: [{ name: 'Island Circuit', kind: 'custom_region' }],
        customRegions: [{ name: 'Island Circuit', nation_names: ['Iceland'] }],
      }),
      'Iceland',
    )
  })
})

describe('validateCreateTeamForm', () => {
  const complete = {
    name: 'Osaka',
    nick_name: 'Storm',
    abbreviation: 'OSK',
    city: 'Osaka',
    league_id: '4',
    division_id: '9',
    country: '',
  }

  it('accepts identity and placement when country is fixed', () => {
    assert.equal(validateCreateTeamForm(complete, { countryRequired: false }), null)
  })

  it('requires a typed country for multi-country leagues', () => {
    assert.match(validateCreateTeamForm(complete, { countryRequired: true }), /Country/)
  })

  it('requires a division', () => {
    assert.match(validateCreateTeamForm({ ...complete, division_id: '' }), /division/)
  })
})

describe('buildCreateTeamPayload', () => {
  it('sends the fixed country and omits colors and roster flags', () => {
    const payload = buildCreateTeamPayload(
      {
        name: 'Osaka',
        nick_name: 'Storm',
        abbreviation: 'OSK',
        city: 'Osaka',
        league_id: '4',
        division_id: '9',
        country: 'typed',
      },
      'Japan',
    )
    assert.deepEqual(payload, {
      name: 'Osaka',
      nick_name: 'Storm',
      abbreviation: 'OSK',
      city: 'Osaka',
      league_id: 4,
      division_id: 9,
      country: 'Japan',
    })
  })
})

describe('formFromTeamClone', () => {
  it('prefills short-create fields from a club record', () => {
    assert.deepEqual(
      formFromTeamClone({
        name: 'Osaka',
        nick_name: 'Storm',
        abbreviation: 'OSK',
        city: 'Osaka',
        country: 'Japan',
        league_id: 4,
        division_id: 9,
      }),
      {
        name: 'Osaka',
        nick_name: 'Storm',
        abbreviation: 'OSK',
        city: 'Osaka',
        country: 'Japan',
        league_id: '4',
        division_id: '9',
      },
    )
  })
})

describe('league page create handoff', () => {
  it('opens the short form with the league locked', () => {
    assert.equal(leagueLockedCreatePath(12), '/teams/new?league_id=12&lock_league=1')
  })

  it('reads a locked league id only when the league page asked for it', () => {
    const locked = new URLSearchParams('league_id=12&lock_league=1')
    const open = new URLSearchParams('league_id=12')
    assert.equal(lockedLeagueIdFromSearch(locked), '12')
    assert.equal(lockedLeagueIdFromSearch(open), '')
    assert.equal(leaguePageAfterCreate('12'), '/leagues/12')
    assert.equal(leaguePageAfterCreate(''), null)
  })
})
