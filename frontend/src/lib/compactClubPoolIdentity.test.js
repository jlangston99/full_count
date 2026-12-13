/*
 * FILE GUIDE — compactClubPoolIdentity.test.js
 * What this is: SIM-552 compact Club identity for pool standings.
 * What the user sees: N/A — CLI tests for the 20-character club label ladder.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'
import { fileURLToPath } from 'node:url'

import { compactClubPoolIdentity, teamName } from './format.js'
import { formatClubNameWithSpot } from './standings.js'

const here = path.dirname(fileURLToPath(import.meta.url))
const srcRoot = path.resolve(here, '..')

describe('compactClubPoolIdentity', () => {
  it('shows Miami Gators when name + nick fits the 20-character budget', () => {
    const team = {
      name: 'Miami',
      nick_name: 'Gators',
      abbreviation: 'MIA',
      display_name: 'Miami Gators',
    }
    assert.equal(compactClubPoolIdentity(team, { maxChars: 20 }), 'Miami Gators')
    assert.equal(teamName(team), 'Miami Gators')
  })

  it('falls back to abbreviation + nick when the full name exceeds 20', () => {
    assert.equal(
      compactClubPoolIdentity(
        { name: 'Philadelphia', nick_name: 'Athletics', abbreviation: 'PHI' },
        { maxChars: 20 },
      ),
      'PHI Athletics',
    )
  })

  it('falls back to abbreviation only when abbr + nick still exceeds 20', () => {
    assert.equal(
      compactClubPoolIdentity(
        {
          name: 'Westchester County',
          nick_name: 'Supercalifragilistic',
          abbreviation: 'WWW',
        },
        { maxChars: 20 },
      ),
      'WWW',
    )
  })

  it('hard-clamps a remaining over-budget string to 20', () => {
    const label = compactClubPoolIdentity(
      { name: 'Somewhere', nick_name: 'Supercalifragilisticexpialidocious' },
      { maxChars: 20 },
    )
    assert.equal(label.length, 20)
    assert.equal(label, 'Supercalifragilistic')
  })

  it('uses the SIM-419 empty-nickname fallback and never prints an em dash', () => {
    assert.equal(compactClubPoolIdentity({ name: 'Yankees', nick_name: '' }), 'Yankees')
    assert.equal(
      compactClubPoolIdentity({
        name: 'Supercalifragilistics',
        nick_name: '',
        abbreviation: 'SUP',
      }),
      'SUP',
    )
    assert.equal(compactClubPoolIdentity({ name: 'Yankees', nick_name: '' }).includes('\u2014'), false)
    assert.equal(compactClubPoolIdentity({ name: 'Yankees', nick_name: null }).includes('—'), false)
  })

  it('keeps national Nation identity as location/name only', () => {
    assert.equal(
      compactClubPoolIdentity({
        name: 'Cuba',
        nick_name: 'Lions',
        abbreviation: 'CUB',
        is_national: true,
      }),
      'Cuba',
    )
  })

  it('keeps spot suffixes outside the 20-character identity budget', () => {
    const identity = compactClubPoolIdentity(
      { name: 'Mexico City', nick_name: 'Aztecs', abbreviation: 'MEX' },
      { maxChars: 20 },
    )
    assert.equal(identity, 'Mexico City Aztecs')
    assert.equal(identity.length, 18)
    assert.equal(
      formatClubNameWithSpot({ name: identity, spot_marker: 'X' }),
      'Mexico City Aztecs— X',
    )
    assert.ok(formatClubNameWithSpot({ name: identity, spot_marker: 'X' }).length > 20)
  })
})

describe('PoolStandings club identity wiring', () => {
  const poolStandings = fs.readFileSync(path.join(srcRoot, 'components/PoolStandings.jsx'), 'utf8')
  const tournament = fs.readFileSync(path.join(srcRoot, 'pages/Tournament.jsx'), 'utf8')
  const home = fs.readFileSync(path.join(srcRoot, 'pages/Home.jsx'), 'utf8')
  const almanac = fs.readFileSync(path.join(srcRoot, 'pages/Almanac.jsx'), 'utf8')

  it('renders compact club identity in PoolClubName and keeps abbreviation tips', () => {
    assert.match(poolStandings, /compactClubPoolIdentity/)
    assert.match(poolStandings, /TEAM_NAME_MAX_CHARS/)
    assert.match(poolStandings, /teamName\(team\)/)
    assert.match(poolStandings, /POOL_STANDINGS_ABBR_TIPS/)
    assert.match(poolStandings, /AbbreviationTips/)
    assert.equal(poolStandings.includes("header: 'Club nickname'"), false)
    assert.equal(/nick_name/.test(poolStandings), false)
  })

  it('applies PoolStandings on Tournament, Home, and Almanac club pools', () => {
    for (const source of [tournament, home, almanac]) {
      assert.match(source, /import PoolStandings from/)
      assert.match(source, /<PoolStandings/)
    }
  })
})
