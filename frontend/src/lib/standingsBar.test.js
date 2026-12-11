/*
 * FILE GUIDE — standingsBar.test.js
 * What this is: Unit tests for authored vs logo standings bars (SIM-312).
 * What the user sees: N/A — CLI tests for row paint and the logo-default fallback.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  defaultStandingsBar,
  getBrandRowStyle,
  parseAuthoredStandingsBar,
  standingsBarError,
} from './format.js'
import { enrichNationsWithTeams } from './nations.js'

const LOGO = 'logos/teams/bar_club_AA0000_00BB00_0000CC_FFFFFF.png'

describe('getBrandRowStyle standings bar', () => {
  it('keeps today’s logo palette when no bar is authored', () => {
    const entity = {
      logo_path: LOGO,
      color_primary: '#111111',
      color_secondary: '#222222',
    }
    const fallback = getBrandRowStyle(entity)
    const explicit = getBrandRowStyle({
      ...entity,
      standings_bar: defaultStandingsBar(entity),
    })
    assert.deepEqual(fallback, explicit)
    assert.equal(fallback.color, '#AA0000')
    assert.match(fallback.backgroundImage, /#AA0000/)
    assert.match(fallback.backgroundImage, /#00BB00/)
    assert.match(fallback.backgroundImage, /#0000CC/)
    assert.match(fallback.backgroundImage, /#FFFFFF/)
    assert.equal(fallback['--brand-bar-count'], '4')
  })

  it('uses white as type when a two-color palette includes white', () => {
    const style = getBrandRowStyle({
      logo_path: 'logos/nations/Canada_b90b2e_ffffff.png',
    })
    assert.equal(style.color, '#FFFFFF')
    assert.match(style.backgroundColor, /#B90B2E/i)
  })

  it('uses black as the fill when a two-color palette includes black', () => {
    const style = getBrandRowStyle({
      logo_path: 'logos/teams/club_ff0000_000000.png',
    })
    assert.equal(style.color, '#FF0000')
    assert.match(style.backgroundColor, /#000000/i)
  })

  it('paints black fill and white type when those are the only two colors', () => {
    const style = getBrandRowStyle({
      logo_path: 'logos/teams/club_ffffff_000000.png',
    })
    assert.equal(style.color, '#FFFFFF')
    assert.match(style.backgroundColor, /#000000/i)
  })

  it('uses the other color as fill when a three-color palette includes black and white', () => {
    const whiteFirst = getBrandRowStyle({
      logo_path: 'logos/teams/club_b90b2e_ffffff_000000.png',
    })
    assert.equal(whiteFirst.color, '#FFFFFF')
    assert.match(whiteFirst.backgroundColor, /#B90B2E/i)

    const blackFirst = getBrandRowStyle({
      logo_path: 'logos/teams/club_000000_b90b2e_ffffff.png',
    })
    assert.equal(blackFirst.color, '#000000')
    assert.match(blackFirst.backgroundColor, /#B90B2E/i)
  })

  it('uses stored primary and secondary when the logo has no palette', () => {
    const style = getBrandRowStyle({
      logo_path: null,
      color_primary: '#010203',
      color_secondary: '#040506',
    })
    assert.equal(style.color, '#010203')
    assert.match(style.backgroundImage, /#010203/)
    assert.match(style.backgroundImage, /#040506/)
    assert.equal(style['--brand-bar-count'], '2')
  })

  it('prefers an authored bar over the logo palette', () => {
    const style = getBrandRowStyle({
      logo_path: LOGO,
      color_primary: '#111111',
      color_secondary: '#222222',
      standings_bar: {
        bars: ['ff00aa'],
        background: '#101010',
        text: '#f5e642',
      },
    })
    assert.equal(style.color, '#F5E642')
    assert.match(style.backgroundImage, /#FF00AA/)
    assert.match(style.backgroundColor, /#101010/i)
    assert.equal(style['--brand-bar-count'], '1')
    assert.doesNotMatch(style.backgroundImage, /#AA0000/)
  })

  it('ignores a broken authored bar and falls back', () => {
    const entity = {
      logo_path: LOGO,
      color_primary: '#111111',
      color_secondary: '#222222',
      standings_bar: { bars: [], background: '#101010', text: '#FFFFFF' },
    }
    assert.equal(parseAuthoredStandingsBar(entity.standings_bar), null)
    assert.equal(getBrandRowStyle(entity).color, '#AA0000')
    assert.equal(standingsBarError(null), null)
    assert.ok(standingsBarError(entity.standings_bar))
  })

  it('copies a national team bar onto nation list rows', () => {
    const rows = enrichNationsWithTeams(
      [{ id: 1, name: 'Japan' }],
      [
        {
          id: 9,
          name: 'Japan',
          color_primary: '#111111',
          color_secondary: '#222222',
          standings_bar: { bars: ['#FF00AA'], background: '#101010', text: '#F5E642' },
        },
      ],
    )
    assert.equal(getBrandRowStyle(rows[0]).color, '#F5E642')
  })
})
