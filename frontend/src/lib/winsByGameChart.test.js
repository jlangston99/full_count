import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { buildTeamWinSeries, filterGamesForSeason } from './winsByGameChart.js'

describe('filterGamesForSeason', () => {
  const games = [
    { id: 1, season: 2000, status: 'final' },
    { id: 2, season: 2001, status: 'final' },
    { id: 3, season: '2001', status: 'scheduled' },
  ]

  it('returns all games when season is omitted', () => {
    assert.equal(filterGamesForSeason(games).length, 3)
    assert.equal(filterGamesForSeason(games, null).length, 3)
    assert.equal(filterGamesForSeason(games, '').length, 3)
  })

  it('keeps only the requested season', () => {
    const filtered = filterGamesForSeason(games, 2001)
    assert.deepEqual(
      filtered.map((game) => game.id),
      [2, 3],
    )
  })

  it('coerces string season values', () => {
    const filtered = filterGamesForSeason(games, '2000')
    assert.deepEqual(
      filtered.map((game) => game.id),
      [1],
    )
  })
})

describe('buildTeamWinSeries', () => {
  it('ignores prior-season games when the caller already filtered', () => {
    const currentSeasonGames = filterGamesForSeason(
      [
        {
          id: 1,
          season: 2000,
          status: 'final',
          date: '2000-04-01',
          home_team: { id: 10 },
          away_team: { id: 20 },
          home_score: 4,
          away_score: 1,
        },
        {
          id: 2,
          season: 2001,
          status: 'final',
          date: '2001-04-01',
          home_team: { id: 10 },
          away_team: { id: 20 },
          home_score: 2,
          away_score: 3,
        },
      ],
      2001,
    )
    const series = buildTeamWinSeries(currentSeasonGames, [10, 20])
    assert.deepEqual(series[10], [{ gp: 1, wins: 0 }])
    assert.deepEqual(series[20], [{ gp: 1, wins: 1 }])
  })

  it('skips tournament games', () => {
    const series = buildTeamWinSeries(
      [
        {
          id: 3,
          season: 2001,
          status: 'final',
          tournament_id: 9,
          date: '2001-10-01',
          home_team: { id: 10 },
          away_team: { id: 20 },
          home_score: 5,
          away_score: 0,
        },
      ],
      [10],
    )
    assert.deepEqual(series[10], [])
  })
})
