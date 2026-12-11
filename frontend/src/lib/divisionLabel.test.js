/*
 * FILE GUIDE — divisionLabel.test.js
 * What this is: Unit tests for SIM-410 formatFullDivisionName count-based labels.
 * What the user sees: N/A — CLI tests for full division display names.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  formatFullDivisionName,
  formatStandingsScopeLabel,
  structureCountsForRow,
} from './standings.js'

describe('formatFullDivisionName', () => {
  it('1 subleague × 1 division → league only', () => {
    assert.equal(
      formatFullDivisionName({
        leagueName: 'ESL',
        subleagueName: 'Main',
        divisionName: 'West',
        subleagueCount: 1,
        divisionCount: 1,
      }),
      'ESL',
    )
  })

  it('1 subleague × N divisions → league + division', () => {
    assert.equal(
      formatFullDivisionName({
        leagueName: 'ESL',
        subleagueName: 'Main',
        divisionName: 'West',
        subleagueCount: 1,
        divisionCount: 4,
      }),
      'ESL West',
    )
  })

  it('M subleagues × N divisions → league + subleague + division', () => {
    assert.equal(
      formatFullDivisionName({
        leagueName: 'Major League',
        subleagueName: 'American',
        divisionName: 'East',
        subleagueCount: 2,
        divisionCount: 6,
      }),
      'Major League American East',
    )
  })

  it('M subleagues × 1 division → league + subleague', () => {
    assert.equal(
      formatFullDivisionName({
        leagueName: 'World League',
        subleagueName: 'North',
        divisionName: 'Only',
        subleagueCount: 2,
        divisionCount: 1,
      }),
      'World League North',
    )
  })

  it('scopedToLeague omits league and still applies count rules', () => {
    assert.equal(
      formatFullDivisionName({
        leagueName: 'ESL',
        subleagueName: 'American',
        divisionName: 'West',
        subleagueCount: 2,
        divisionCount: 4,
        scopedToLeague: true,
      }),
      'American West',
    )
    assert.equal(
      formatFullDivisionName({
        leagueName: 'ESL',
        subleagueName: 'Main',
        divisionName: 'West',
        subleagueCount: 1,
        divisionCount: 1,
        scopedToLeague: true,
      }),
      'West',
    )
  })
})

describe('structureCountsForRow / formatStandingsScopeLabel', () => {
  const rows = [
    { league_id: 1, league_name: 'ESL', subleague_id: 10, subleague_name: 'AL', division_id: 100, division_name: 'East' },
    { league_id: 1, league_name: 'ESL', subleague_id: 10, subleague_name: 'AL', division_id: 101, division_name: 'West' },
    { league_id: 1, league_name: 'ESL', subleague_id: 11, subleague_name: 'NL', division_id: 102, division_name: 'East' },
    { league_id: 2, league_name: 'Solo', subleague_id: 20, subleague_name: 'Main', division_id: 200, division_name: 'Only' },
  ]

  it('counts unique subleagues and divisions per league', () => {
    assert.deepEqual(structureCountsForRow(rows[0], rows), { subleagueCount: 2, divisionCount: 3 })
    assert.deepEqual(structureCountsForRow(rows[3], rows), { subleagueCount: 1, divisionCount: 1 })
  })

  it('formats standings scope with full league name and space separators', () => {
    assert.equal(formatStandingsScopeLabel(rows[0], { allRows: rows }), 'ESL AL East')
    assert.equal(formatStandingsScopeLabel(rows[3], { allRows: rows }), 'Solo')
    assert.equal(
      formatStandingsScopeLabel(rows[0], { allRows: rows, scopedToLeague: true }),
      'AL East',
    )
  })
})
