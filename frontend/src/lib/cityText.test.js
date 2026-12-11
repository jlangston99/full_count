/*
 * FILE GUIDE — cityText.test.js
 * What this is: SIM-513 regression tests for the semantic city-text role.
 * What the user sees: City/location copy stays on a semantic token, not team paint.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  brandCityTextStyle,
  brandIdentityTextStyle,
  getBrandGradientStyle,
  getBrandRowStyle,
  getMatchupCardStyle,
} from './format.js'
import {
  CITY_TEXT_BRAND_VAR,
  CITY_TEXT_CLASS,
  cityTextClassName,
} from './cityText.js'

const here = path.dirname(fileURLToPath(import.meta.url))
const srcRoot = path.resolve(here, '..')

describe('city text role (SIM-513)', () => {
  it('composes the shared class with layout utilities', () => {
    assert.equal(CITY_TEXT_CLASS, 'text-city')
    assert.equal(CITY_TEXT_BRAND_VAR, '--brand-city-text')
    assert.equal(cityTextClassName('text-xs', '', null, false), 'text-city text-xs')
    assert.equal(cityTextClassName(), 'text-city')
  })

  it('defines light and dark semantic tokens plus a brand override hook', () => {
    const css = fs.readFileSync(path.join(srcRoot, 'index.css'), 'utf8')
    assert.match(css, /--city-text:\s*var\(--ink-muted\)/)
    assert.match(css, /--color-city:\s*var\(--city-text\)/)
    assert.match(css, /\.text-city\s*\{[^}]*var\(--brand-city-text,\s*var\(--city-text\)\)/s)
  })

  it('uses the row type color for city text on branded rows', () => {
    const row = getBrandRowStyle({ color_primary: '#112233', color_secondary: '#445566' })
    assert.equal(row['--brand-identity-text'], '#112233')
    assert.equal(row['--brand-city-text'], '#112233')
    assert.deepEqual(brandCityTextStyle(), {
      color: 'var(--brand-city-text, var(--city-text))',
    })

    const panel = getBrandGradientStyle({ color_primary: '#112233', color_secondary: '#445566' })
    assert.equal(panel['--brand-city-text'], 'var(--city-text)')

    const matchup = getMatchupCardStyle(
      { color_primary: '#112233', color_secondary: '#445566' },
      { color_primary: '#778899', color_secondary: '#aabbcc' },
    )
    assert.equal(matchup['--brand-city-text'], 'var(--city-text)')
  })

  it('uses one identity style for team name, nickname, and abbreviation', () => {
    const team = { color_primary: '#112233', color_secondary: '#445566' }
    assert.deepEqual(brandIdentityTextStyle(team), {
      color: 'var(--brand-identity-text, #112233)',
    })
    assert.equal(getBrandRowStyle(team)['--brand-identity-text'], '#112233')
  })

  it('exposes a CityText component for rendering city/location copy', () => {
    const source = fs.readFileSync(path.join(srcRoot, 'components', 'CityText.jsx'), 'utf8')
    assert.match(source, /function CityText\(/)
    assert.match(source, /cityTextClassName\(className\)/)
    assert.match(source, /brandCityTextStyle\(\)/)
    assert.match(source, /style=\{\{ \.\.\.brandCityTextStyle\(\), \.\.\.style \}\}/)
    assert.match(source, /export default CityText/)
  })

  it('keeps team name, nickname, and abbreviation on the shared identity style', () => {
    const teamMark = fs.readFileSync(path.join(srcRoot, 'components', 'TeamMark.jsx'), 'utf8')
    assert.match(teamMark, /brandIdentityTextStyle\(team\)/)
    assert.match(teamMark, /style=\{brandIdentityTextStyle\(team\)\}/)
    assert.doesNotMatch(teamMark, /CityText/)

    const standings = fs.readFileSync(path.join(srcRoot, 'lib', 'standingsColumns.jsx'), 'utf8')
    assert.match(standings, /style=\{brandIdentityTextStyle\(row\)\}/)
    assert.doesNotMatch(standings, /brandTextColor/)

    const listColumns = fs.readFileSync(path.join(srcRoot, 'lib', 'listColumns.jsx'), 'utf8')
    assert.match(listColumns, /entity=\{row\}/)
    assert.match(listColumns, /function AbbrCell\(\{ value, title, entity = null \}\)/)
  })

  it('paints Club Rankings with the standings row format', () => {
    const source = fs.readFileSync(path.join(srcRoot, 'pages', 'ClubRankings.jsx'), 'utf8')
    assert.match(source, /getBrandRowStyle/)
    assert.match(source, /getRowStyle=\{\(row\) => getBrandRowStyle\(row\)\}/)
    assert.match(source, /STANDINGS_TABLE_TEXT_CLASS/)
  })
})