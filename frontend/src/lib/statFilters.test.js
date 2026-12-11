/*
 * FILE GUIDE — statFilters.test.js
 * What this is: Unit tests for the shared URL-driven stat filter model (SIM-246).
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  DEFAULT_MIN_PA,
  describeStatFilterState,
  fieldingStatsRecorded,
  filterSplitStatRows,
  filterStatLines,
  isInvalidSplitDateCombo,
  parseStatFilters,
  resolvePlayerSplit,
  serializeStatFilterQuery,
  splitDisplayLabel,
  splitToStoreParts,
  stepPlayerSplit,
  writeStatFiltersToParams,
} from './statFilters.js'

describe('parseStatFilters', () => {
  it('defaults qualified mins and competition toggles', () => {
    const filters = parseStatFilters(new URLSearchParams())
    assert.equal(filters.qualified, true)
    assert.equal(filters.minPa, DEFAULT_MIN_PA)
    assert.equal(filters.minIp, 5)
    assert.equal(filters.leaguePlay, true)
    assert.equal(filters.tourneyPlay, false)
    assert.equal(filters.ntPlay, false)
    assert.equal(filters.split, '')
  })

  it('reads split, dates, position, and raw mode from the URL', () => {
    const params = new URLSearchParams(
      'split=vsL&from=2000-04-01&to=2000-04-14&position=SS&qualified=0&minPa=0&minIp=0&tourneyPlay=1',
    )
    const filters = parseStatFilters(params)
    assert.equal(filters.split, 'vsL')
    assert.equal(filters.from, '92')
    assert.equal(filters.to, '105')
    assert.equal(filters.position, 'SS')
    assert.equal(filters.qualified, false)
    assert.equal(filters.minPa, 0)
    assert.equal(filters.tourneyPlay, true)
  })
})

describe('writeStatFiltersToParams / serialize', () => {
  it('round-trips shared keys and clears page when asked', () => {
    const params = new URLSearchParams('page=3&seasons=2000')
    writeStatFiltersToParams(
      params,
      {
        split: 'home',
        from: '122',
        to: '',
        position: 'CF',
        qualified: false,
        minPa: 10,
        minIp: 2,
        leaguePlay: true,
        tourneyPlay: false,
      },
      { clearPage: true },
    )
    assert.equal(params.get('split'), 'home')
    assert.equal(params.get('from'), '122')
    assert.equal(params.get('to'), null)
    assert.equal(params.get('position'), 'CF')
    assert.equal(params.get('qualified'), '0')
    assert.equal(params.get('page'), null)
    assert.equal(params.get('seasons'), '2000')
    assert.match(serializeStatFilterQuery({ split: 'away', qualified: true, minPa: 50, minIp: 5 }), /split=away/)
  })
})

describe('describeStatFilterState', () => {
  it('flags vs-hand + day range and inverted days', () => {
    assert.equal(isInvalidSplitDateCombo({ split: 'vsL', from: '1' }), true)
    const bad = describeStatFilterState({ split: 'vsR', from: '1', to: '32' })
    assert.equal(bad.ok, false)
    assert.match(bad.message, /vs L\/R/)

    const inverted = describeStatFilterState({ from: '100', to: '50' })
    assert.equal(inverted.ok, false)
    assert.match(inverted.message, /From day is after/)

    assert.equal(describeStatFilterState({ split: 'home', from: '1' }).ok, true)
  })
})

describe('client-side row filters', () => {
  it('filters split rows by type and season year bounds', () => {
    const rows = [
      { season: 2000, split_type: 'home_away', split_value: 'home', pa: 40 },
      { season: 2000, split_type: 'vs_hand', split_value: 'L', pa: 20 },
      { season: 2001, split_type: 'home_away', split_value: 'home', pa: 60 },
    ]
    assert.equal(splitToStoreParts('home')?.split_value, 'home')
    const filtered = filterSplitStatRows(rows, {
      split: 'home',
      from: '91',
      to: '244',
      minPa: 0,
    })
    assert.equal(filtered.length, 2)
    assert.deepEqual(
      filtered.map((row) => row.season).sort(),
      [2000, 2001],
    )
  })

  it('returns empty for invalid combos', () => {
    assert.deepEqual(
      filterStatLines([{ season: 2000, pa: 100, position: 'SS' }], { split: 'vsL', from: '1' }),
      [],
    )
  })

  it('applies position and PA floors', () => {
    const rows = [
      { season: 2000, position: 'SS', pa: 80 },
      { season: 2000, position: 'CF', pa: 80 },
      { season: 2000, position: 'SS', pa: 10 },
    ]
    const filtered = filterStatLines(rows, { position: 'SS', minPa: 50, qualified: true }, { side: 'batting' })
    assert.equal(filtered.length, 1)
    assert.equal(filtered[0].position, 'SS')
  })
})

describe('SIM-294 split labels and fielding visibility', () => {
  it('steps one player split at a time', () => {
    assert.equal(resolvePlayerSplit(''), '')
    assert.equal(resolvePlayerSplit('nope'), '')
    assert.equal(resolvePlayerSplit('vsL'), 'vsL')
    assert.equal(stepPlayerSplit('', 1), 'home')
    assert.equal(stepPlayerSplit('home', 1), 'away')
    assert.equal(stepPlayerSplit('away', 1), 'vsL')
    assert.equal(stepPlayerSplit('vsL', 1), 'vsR')
    assert.equal(stepPlayerSplit('vsR', 1), '')
    assert.equal(stepPlayerSplit('home', -1), '')
    assert.equal(stepPlayerSplit('', -1), 'vsR')
  })

  it('labels home/away and vs L/R for the player page', () => {
    assert.equal(splitDisplayLabel({ split_type: 'home_away', split_value: 'home' }), 'Home')
    assert.equal(splitDisplayLabel({ split_type: 'home_away', split_value: 'away' }), 'Away')
    assert.equal(splitDisplayLabel({ split_type: 'vs_hand', split_value: 'L' }), 'vs L')
    assert.equal(splitDisplayLabel({ split_type: 'vs_hand', split_value: 'R' }), 'vs R')
  })

  it('shows fielding columns only after the engine writes them', () => {
    assert.equal(fieldingStatsRecorded([{ putouts: null, assists: null, double_plays: null, errors: 0 }]), false)
    assert.equal(fieldingStatsRecorded([{ putouts: 0, assists: 1, double_plays: 0 }]), true)
  })

  it('reads the national-team leaderboard toggle', () => {
    const filters = parseStatFilters(new URLSearchParams('ntPlay=1&tourneyPlay=0'))
    assert.equal(filters.ntPlay, true)
    assert.equal(filters.tourneyPlay, false)
  })
})
