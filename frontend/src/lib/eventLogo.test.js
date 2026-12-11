import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { buildEventLogoResolvePath, mergeEventLogoPayload } from './eventLogo.js'

describe('buildEventLogoResolvePath (SIM-489)', () => {
  it('builds a tournament logo resolver URL by event name', () => {
    assert.equal(
      buildEventLogoResolvePath({ name: 'American Cup', abbreviation: 'AMRC' }),
      '/api/logos/resolve?folder=tournaments&name=American+Cup&abbreviation=AMRC',
    )
  })

  it('returns null without an event name', () => {
    assert.equal(buildEventLogoResolvePath({ name: '   ' }), null)
  })
})

describe('mergeEventLogoPayload (SIM-489)', () => {
  it('uses resolver art and colors on an event entity', () => {
    const entity = { id: 9, name: 'American Cup', abbreviation: 'AMRC' }
    const merged = mergeEventLogoPayload(entity, {
      logo_path: '/static/logos/tournaments/american_cup_AMRC_d4003a_001e45.png',
      color_primary: '#D4003A',
      color_secondary: '#001E45',
      variants: {
        main: '/static/logos/tournaments/american_cup_AMRC_d4003a_001e45.png',
      },
    })
    assert.equal(merged.logo_path, '/static/logos/tournaments/american_cup_AMRC_d4003a_001e45.png')
    assert.deepEqual(merged.logo_paths, {
      main: '/static/logos/tournaments/american_cup_AMRC_d4003a_001e45.png',
    })
    assert.equal(merged.logo_missing, false)
    assert.equal(merged.color_primary, '#D4003A')
    assert.equal(merged.color_secondary, '#001E45')
    assert.equal(merged.name, 'American Cup')
  })

  it('keeps the original entity when no art was found', () => {
    const entity = { id: 9, name: 'American Cup', abbreviation: 'AMRC' }
    assert.equal(
      mergeEventLogoPayload(entity, {
        logo_path: null,
        color_primary: null,
        color_secondary: null,
        variants: null,
      }),
      entity,
    )
  })
})