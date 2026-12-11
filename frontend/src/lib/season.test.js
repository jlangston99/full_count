import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  filterInWorldSeasons,
  isHistoricalSeason,
  leagueDetailPath,
  nextSeasonSearchParams,
} from './season.js'

describe('filterInWorldSeasons', () => {
  it('drops fictional pre-epoch years', () => {
    assert.deepEqual(filterInWorldSeasons([2001, 1999, 2000, '1998']), [2001, 2000])
  })
})

describe('isHistoricalSeason', () => {
  it('is true when view year differs from live clock', () => {
    assert.equal(isHistoricalSeason(2000, 2001), true)
    assert.equal(isHistoricalSeason('1999', 2001), true)
  })

  it('is false for live year or missing values', () => {
    assert.equal(isHistoricalSeason(2001, 2001), false)
    assert.equal(isHistoricalSeason(null, 2001), false)
    assert.equal(isHistoricalSeason(2000, null), false)
    assert.equal(isHistoricalSeason('x', 2001), false)
  })
})

describe('leagueDetailPath', () => {
  it('builds live and historical league routes', () => {
    assert.equal(leagueDetailPath(3), '/leagues/3')
    assert.equal(leagueDetailPath(3, 2000), '/leagues/3?season=2000')
    assert.equal(leagueDetailPath(3, '2000'), '/leagues/3?season=2000')
  })

  it('returns null without a league id', () => {
    assert.equal(leagueDetailPath(null, 2000), null)
    assert.equal(leagueDetailPath('', 2000), null)
  })
})

describe('nextSeasonSearchParams', () => {
  it('pins a past season in the URL without other mutations', () => {
    const next = nextSeasonSearchParams(new URLSearchParams('group=division'), 2000, 2001)
    assert.equal(next.get('season'), '2000')
    assert.equal(next.get('group'), 'division')
  })

  it('clears season when selecting the live clock year', () => {
    const next = nextSeasonSearchParams(new URLSearchParams('season=2000&group=league'), 2001, 2001)
    assert.equal(next.get('season'), null)
    assert.equal(next.get('group'), 'league')
  })

  it('clears invalid season values', () => {
    const next = nextSeasonSearchParams(new URLSearchParams('season=2000'), null, 2001)
    assert.equal(next.get('season'), null)
  })
})
