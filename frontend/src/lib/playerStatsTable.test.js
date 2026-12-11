/*
 * FILE GUIDE — playerStatsTable.test.js
 * What this is: Checks for the unified player Stats table.
 * What the user sees: One table, tournament rows, year and competition filters, two totals.
 * API endpoints: None.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  buildPlayerStatTable,
  careerYearBounds,
  ipToOuts,
  outsToIp,
  parsePlayerStatFilters,
  rowHasPlayingTime,
  selectionAfterToggle,
  tournamentFilterKey,
  writePlayerStatFilters,
} from './playerStatsTable.js'

const career = [
  {
    season: 2098,
    league_id: 1,
    league_abbreviation: 'NL',
    league_name: 'National League',
    team_id: 10,
    team_abbreviation: 'NY',
    pa: 100,
    ab: 90,
    hits: 30,
    hr: 5,
    bb: 8,
    hbp: 1,
    sf: 1,
    ip: 0,
    er: 0,
    h: 0,
  },
  {
    season: 2099,
    league_id: 2,
    league_abbreviation: 'AL',
    league_name: 'American League',
    team_id: 11,
    team_abbreviation: 'BOS',
    pa: 50,
    ab: 40,
    hits: 10,
    hr: 1,
    bb: 6,
    hbp: 0,
    sf: 0,
    ip: 5.1,
    er: 3,
    h: 4,
  },
]

const tournaments = [
  {
    season: 2099,
    tournament_id: 7,
    tournament_name: 'World Series 2099',
    tournament_abbreviation: 'WS',
    team_id: 11,
    team_abbreviation: 'BOS',
    pa: 20,
    ab: 18,
    hits: 6,
    hr: 2,
    bb: 2,
    hbp: 0,
    sf: 0,
  },
  {
    season: 2098,
    tournament_id: 8,
    tournament_name: 'World Series 2098',
    tournament_abbreviation: 'WS',
    team_id: 10,
    pa: 10,
    ab: 9,
    hits: 2,
    hr: 0,
    bb: 1,
    hbp: 0,
    sf: 0,
  },
]

const splits = [
  { season: 2098, split_type: 'home_away', split_value: 'home', pa: 60, ab: 54, hits: 18, hr: 3, bb: 5, so: 10, hbp: 1, sf: 1, ip: 0, er: 0, h_allowed: 0, bb_allowed: 0, so_pitched: 0 },
  { season: 2098, split_type: 'home_away', split_value: 'away', pa: 40, ab: 36, hits: 12, hr: 2, bb: 3, so: 8, hbp: 0, sf: 0, ip: 0, er: 0, h_allowed: 0, bb_allowed: 0, so_pitched: 0 },
  { season: 2098, split_type: 'vs_hand', split_value: 'L', pa: 70, ab: 60, hits: 20, hr: 4, bb: 6, so: 12, hbp: 1, sf: 1, ip: 0, er: 0, h_allowed: 0, bb_allowed: 0, so_pitched: 0 },
  { season: 2098, split_type: 'vs_hand', split_value: 'R', pa: 30, ab: 30, hits: 10, hr: 1, bb: 2, so: 6, hbp: 0, sf: 0, ip: 0, er: 0, h_allowed: 0, bb_allowed: 0, so_pitched: 0 },
  { season: 2099, split_type: 'home_away', split_value: 'home', pa: 20, ab: 16, hits: 4, hr: 1, bb: 2, so: 4, hbp: 0, sf: 0, ip: 3.0, er: 1, h_allowed: 2, bb_allowed: 1, so_pitched: 3 },
  { season: 2099, split_type: 'home_away', split_value: 'away', pa: 30, ab: 24, hits: 6, hr: 0, bb: 4, so: 5, hbp: 0, sf: 0, ip: 2.1, er: 2, h_allowed: 2, bb_allowed: 1, so_pitched: 2 },
  { season: 2099, split_type: 'vs_hand', split_value: 'L', pa: 15, ab: 12, hits: 3, hr: 0, bb: 2, so: 3, hbp: 0, sf: 0, ip: 2.0, er: 1, h_allowed: 1, bb_allowed: 1, so_pitched: 2 },
  { season: 2099, split_type: 'vs_hand', split_value: 'R', pa: 35, ab: 28, hits: 7, hr: 1, bb: 4, so: 6, hbp: 0, sf: 0, ip: 3.1, er: 2, h_allowed: 3, bb_allowed: 1, so_pitched: 3 },
]

function table(filters = {}, extra = {}) {
  return buildPlayerStatTable({
    careerStats: career,
    tournamentStats: tournaments,
    splitStats: splits,
    filters,
    bounds: { start: 2098, end: 2100 },
    role: 'batting',
    ...extra,
  })
}

describe('player stats table', () => {
  it('uses one table with a tournament row per event and one checkbox per tournament', () => {
    assert.equal(tournamentFilterKey(tournaments[0]), 'WS')
    assert.equal(tournamentFilterKey(tournaments[1]), 'WS')
    const view = table()
    assert.equal(view.competitions.leagues.map((item) => item.label).join(','), 'AL,NL')
    assert.equal(view.competitions.tournaments.length, 1)
    assert.equal(view.competitions.tournaments[0].id, 'WS')
    const events = view.body.filter((row) => row.lineKind === 'tournament')
    assert.equal(events.length, 2)
    assert.equal(view.body.filter((row) => row.lineKind === 'league').length, 2)
    const totals = view.rows.filter((row) => row.rowKey === 'total-filtered' || row.rowKey === 'total-career')
    assert.deepEqual(
      totals.map((row) => row.season),
      ['Filtered', 'Career'],
    )
    assert.deepEqual(
      view.rows.filter((row) => row.rowKind === 'with').map((row) => row.season),
      ['with BOS', 'with NY'],
    )
    assert.equal(view.rows.find((row) => row.season === 'with NY').pa, 110)
    assert.equal(view.rows.find((row) => row.season === 'with BOS').pa, 70)
  })

  it('drops unplayed 0-0 placeholder seasons from the table', () => {
    const empty = {
      season: 2100,
      league_id: 1,
      league_abbreviation: 'NL',
      team_id: 10,
      team_abbreviation: 'NY',
      games: 0,
      pa: 0,
      ab: 0,
      hits: 0,
      ip: 0,
    }
    const view = table({}, { careerStats: [...career, empty] })
    assert.equal(view.body.some((row) => Number(row.season) === 2100), false)
    assert.equal(rowHasPlayingTime(empty), false)
    assert.deepEqual(careerYearBounds([...career, empty], tournaments, { currentSeason: 2100, retired: false }), {
      start: 2098,
      end: 2100,
    })
  })

  it('adds with-rows for national teams after clubs', () => {
    const view = table(
      {},
      {
        tournamentStats: [
          ...tournaments,
          {
            season: 2099,
            tournament_id: 9,
            tournament_name: 'World Cup',
            tournament_abbreviation: 'WC',
            team_id: 99,
            team_abbreviation: 'USA',
            is_national: true,
            pa: 12,
            ab: 11,
            hits: 4,
            hr: 1,
            bb: 1,
            hbp: 0,
            sf: 0,
          },
        ],
      },
    )
    assert.deepEqual(
      view.rows.filter((row) => row.rowKind === 'with').map((row) => row.season),
      ['with BOS', 'with NY', 'with USA'],
    )
    assert.equal(view.rows.find((row) => row.season === 'with USA').competitionLabel, 'National team')
  })

  it('defaults the year window to career start and the later of career end or the live season', () => {
    assert.deepEqual(careerYearBounds(career, tournaments, { currentSeason: 2100, retired: false }), {
      start: 2098,
      end: 2100,
    })
    assert.deepEqual(careerYearBounds(career, tournaments, { currentSeason: 2105, retired: true }), {
      start: 2098,
      end: 2099,
    })
  })

  it('filters by league, tournament, and years without dropping the career comparison', () => {
    const nlOnly = table({ leagues: new Set(['1']), tournaments: new Set() })
    assert.deepEqual(
      nlOnly.body.map((row) => row.competitionLabel),
      ['NL'],
    )
    assert.equal(nlOnly.totals[0].pa, 100)
    assert.equal(nlOnly.totals[1].pa, 180)

    const late = table({ yearFrom: 2099, yearTo: 2099 })
    assert.deepEqual(
      late.body.map((row) => `${row.season}:${row.lineKind}`),
      ['2099:league', '2099:tournament'],
    )
    assert.equal(late.totals[0].pa, 70)
    assert.equal(late.totals[1].pa, 180)
  })

  it('keeps home/away and vs L/R as separate families', () => {
    const all = table()
    const home = table({ split: 'home' })
    const away = table({ split: 'away' })
    const vsL = table({ split: 'vsL' })
    const vsR = table({ split: 'vsR' })

    assert.equal(home.totals[1].pa + away.totals[1].pa, 150)
    assert.equal(vsL.totals[1].pa + vsR.totals[1].pa, 150)
    assert.equal(all.totals[1].pa, 180)
    assert.notEqual(home.totals[1].pa + vsL.totals[1].pa, all.totals[1].pa)
    assert.equal(home.body.filter((row) => row.lineKind === 'tournament' && row.statsHidden).length, 2)
    assert.equal(home.totals[0].pa, 80)
    const homeLeague = home.body.find((row) => row.season === 2099 && row.lineKind === 'league')
    const awayLeague = away.body.find((row) => row.season === 2099 && row.lineKind === 'league')
    assert.equal(ipToOuts(homeLeague.ip) + ipToOuts(awayLeague.ip), ipToOuts(5.1))
    assert.equal(outsToIp(ipToOuts(5.1) + ipToOuts(0.2)), 6)
  })

  it('round-trips year and competition params and clears a full selection', () => {
    const params = new URLSearchParams('split=home&yearFrom=2099&leagues=2&tournaments=none')
    const filters = parsePlayerStatFilters(params)
    assert.equal(filters.split, 'home')
    assert.equal(filters.yearFrom, 2099)
    assert.equal(filters.leagues.has('2'), true)
    assert.equal(filters.tournaments.size, 0)

    const leagues = [{ id: 1 }, { id: 2 }]
    assert.equal(selectionAfterToggle(new Set(['2']), leagues, 1, true), null)
    const written = new URLSearchParams()
    writePlayerStatFilters(
      written,
      { split: '', yearFrom: 2098, yearTo: 2100, leagues: null, tournaments: new Set(['WS']) },
      { bounds: { start: 2098, end: 2100 } },
    )
    assert.equal(written.get('yearFrom'), null)
    assert.equal(written.get('tournaments'), 'WS')
    assert.equal(written.get('split'), null)
  })
})
