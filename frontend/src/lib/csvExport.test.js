/*
 * FILE GUIDE — csvExport.test.js
 * What this is: CSV quoting, formula safety, Unicode, and filter/column selection (SIM-506).
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  buildCsvFilename,
  buildLeaderboardsCsvTable,
  buildStandingsCsvTable,
  escapeCsvCell,
  rowsToCsv,
  sanitizeCsvCell,
  seasonFilenamePart,
} from './csvExport.js'

describe('sanitizeCsvCell / escapeCsvCell', () => {
  it('prefixes formula-like cells (= + - @) after leading whitespace', () => {
    assert.equal(sanitizeCsvCell('=SUM(A1)'), "'=SUM(A1)")
    assert.equal(sanitizeCsvCell('+1-555'), "'+1-555")
    assert.equal(sanitizeCsvCell('-3'), "'-3")
    assert.equal(sanitizeCsvCell('@cmd'), "'@cmd")
    assert.equal(sanitizeCsvCell('  =hijack'), "'  =hijack")
  })

  it('quotes commas, quotes, and CR/LF while preserving Unicode', () => {
    assert.equal(escapeCsvCell('a,b'), '"a,b"')
    assert.equal(escapeCsvCell('say "hi"'), '"say ""hi"""')
    assert.equal(escapeCsvCell('line1\nline2'), '"line1\nline2"')
    assert.equal(escapeCsvCell('line1\r\nline2'), '"line1\r\nline2"')
    assert.equal(escapeCsvCell('José Núñez'), 'José Núñez')
    assert.equal(escapeCsvCell('東京'), '東京')
  })

  it('keeps ordinary values unquoted and coerces nullish to empty', () => {
    assert.equal(escapeCsvCell('Yankees'), 'Yankees')
    assert.equal(escapeCsvCell(42), '42')
    assert.equal(escapeCsvCell(null), '')
    assert.equal(escapeCsvCell(undefined), '')
  })
})

describe('rowsToCsv', () => {
  it('emits readable headers and CRLF-joined rows from arrays or objects', () => {
    const fromArrays = rowsToCsv(['Club', 'Note'], [['A,B', '=1'], ['José', 'ok']])
    assert.equal(fromArrays, "Club,Note\r\n\"A,B\",'=1\r\nJosé,ok")

    const fromObjects = rowsToCsv(['Club', 'Note'], [{ Club: 'X', Note: 'y\nz' }])
    assert.equal(fromObjects, 'Club,Note\r\nX,"y\nz"')
  })
})

describe('buildCsvFilename / seasonFilenamePart', () => {
  it('builds spreadsheet-friendly filenames with season identity', () => {
    assert.equal(seasonFilenamePart(2006), '2006')
    assert.equal(seasonFilenamePart([2005, 2006, 2005]), '2005-2006')
    assert.equal(buildCsvFilename(['standings', seasonFilenamePart(2006), 'NL']), 'standings-2006-NL.csv')
    assert.equal(buildCsvFilename(['leaderboards', '2006 / ops+']), 'leaderboards-2006-ops.csv')
  })
})

describe('buildStandingsCsvTable', () => {
  it('exports the filtered grouped dataset with readable headers (no logo)', () => {
    const table = buildStandingsCsvTable({
      rows: [
        {
          id: 1,
          abbreviation: 'NYY',
          name: 'New York',
          nick_name: 'Yankees',
          wins: 90,
          losses: 72,
          games_back: 0,
          power_rating: 1501.4,
          power_rank: 3,
          runs_scored: 700,
          runs_allowed: 650,
          run_diff: 50,
          league_name: 'AL',
          division_name: 'East',
        },
        {
          id: 2,
          abbreviation: 'BOS',
          name: 'Boston',
          nick_name: 'Red Sox',
          wins: 88,
          losses: 74,
          games_back: 2,
          power_rating: 1490,
          power_rank: 8,
          runs_scored: 680,
          runs_allowed: 670,
          run_diff: 10,
          league_name: 'AL',
          division_name: 'East',
        },
      ],
      groupMode: 'division',
      scopedToLeague: true,
    })

    assert.deepEqual(table.headers, [
      'Group',
      'Abbr',
      'Club name',
      'Club nickname',
      'W-L',
      'Win%',
      'GB',
      'Power',
      'Pwr#',
      'R',
      'RA',
      'RDiff',
    ])
    assert.equal(table.rows.length, 2)
    assert.equal(table.rows[0][1], 'NYY')
    assert.equal(table.rows[0][4], '90-72')
    assert.equal(table.rows[0][6], '—')
    assert.equal(table.rows[1][6], '2')
    assert.ok(!table.headers.includes('Logo'))
  })
})

describe('buildLeaderboardsCsvTable', () => {
  it('respects visible board counts and selected stat columns', () => {
    const battingRows = [
      { player_id: 1, player_name: 'Ace', ops_plus: 150, avg: 0.31, team: { abbreviation: 'NYY' } },
      { player_id: 2, player_name: 'Beau', ops_plus: 140, avg: 0.3, team: { abbreviation: 'BOS' } },
      { player_id: 3, player_name: 'Cy', ops_plus: 130, avg: 0.29, team: { abbreviation: 'TB' } },
    ]
    const table = buildLeaderboardsCsvTable({
      battingRows,
      pitchingRows: [],
      visibleByStat: { 'batting-ops_plus': 2 },
    })

    assert.deepEqual(table.headers, ['Side', 'Stat', 'Rank', 'Player', 'Team', 'Value'])
    const opsRows = table.rows.filter((row) => row[1] === 'OPS+')
    assert.equal(opsRows.length, 2)
    assert.deepEqual(opsRows[0], ['Hitting', 'OPS+', '1', 'Ace', 'NYY', '150'])
    assert.deepEqual(opsRows[1], ['Hitting', 'OPS+', '2', 'Beau', 'BOS', '140'])

    const avgRows = table.rows.filter((row) => row[1] === 'AVG')
    assert.equal(avgRows.length, 3)
  })
})
