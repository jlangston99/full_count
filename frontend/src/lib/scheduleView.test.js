import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  buildScheduleUrl,
  emptyScheduleFilters,
  groupScheduleDays,
  groupScheduleGames,
  scheduleDayLabel,
  scheduleEmptyText,
  scheduleGameLinksToDetail,
  scheduleGameResult,
} from './scheduleView.js'

describe('buildScheduleUrl', () => {
  it('requires a season and encodes filters', () => {
    assert.equal(buildScheduleUrl(null), null)
    assert.equal(buildScheduleUrl(2000), '/api/schedule?season=2000')
    assert.equal(
      buildScheduleUrl(2001, {
        ...emptyScheduleFilters(),
        date: '2001-06-15',
        leagueId: '3',
        teamId: '9',
        tournamentId: '4',
      }),
      '/api/schedule?season=2001&date=2001-06-15&league_id=3&team_id=9&tournament_id=4',
    )
  })
})

describe('groupScheduleGames', () => {
  it('keeps ungrouped games chronological and groups only by series_id', () => {
    const games = [
      { id: 1, series_id: null, status: 'final' },
      { id: 2, series_id: 'stage:1:slot:W-R1-1', series_game_number: 2 },
      { id: 3, series_id: 'stage:1:slot:W-R1-1', series_game_number: 1 },
      { id: 4, series_id: null, status: 'scheduled' },
      { id: 5, series_id: 'stage:1:slot:W-R1-2', series_game_number: 1 },
    ]
    const groups = groupScheduleGames(games)
    assert.equal(groups.length, 4)
    assert.equal(groups[0].seriesId, null)
    assert.deepEqual(
      groups[0].games.map((game) => game.id),
      [1],
    )
    assert.equal(groups[1].seriesId, 'stage:1:slot:W-R1-1')
    assert.deepEqual(
      groups[1].games.map((game) => game.id),
      [3, 2],
    )
    assert.match(groups[1].label, /Games 1–2/)
    assert.equal(groups[2].seriesId, null)
    assert.equal(groups[3].seriesId, 'stage:1:slot:W-R1-2')
  })

  it('does not invent series from adjacent matchups without series_id', () => {
    const games = [
      { id: 10, home_team: { id: 1 }, away_team: { id: 2 }, series_id: null },
      { id: 11, home_team: { id: 2 }, away_team: { id: 1 }, series_id: null },
    ]
    const groups = groupScheduleGames(games)
    assert.equal(groups.length, 2)
    assert.equal(groups.every((group) => group.seriesId == null), true)
  })
})

describe('scheduleGameResult', () => {
  it('shows scores for finals and status otherwise', () => {
    assert.equal(scheduleGameResult({ status: 'final', away_score: 4, home_score: 2 }), '4 - 2')
    assert.equal(scheduleGameResult({ status: 'scheduled' }), 'scheduled')
  })
})

describe('scheduleDayLabel', () => {
  it('renders Day N, season year instead of ISO Gregorian dates', () => {
    assert.equal(scheduleDayLabel('2001-06-15', 2001), 'Day 166, 2001')
    assert.equal(scheduleDayLabel('2000-04-01', 2000), 'Day 92, 2000')
    assert.equal(scheduleDayLabel('', 2000), '')
  })
})

describe('groupScheduleDays', () => {
  it('buckets by date then series-groups within each day', () => {
    const days = groupScheduleDays([
      { id: 1, date: '2000-06-01', series_id: null },
      { id: 2, date: '2000-06-02', series_id: 'stage:1:slot:A', series_game_number: 1 },
      { id: 3, date: '2000-06-02', series_id: 'stage:1:slot:A', series_game_number: 2 },
    ])
    assert.equal(days.length, 2)
    assert.equal(days[0].date, '2000-06-01')
    assert.equal(days[1].groups.length, 1)
    assert.deepEqual(
      days[1].groups[0].games.map((game) => game.id),
      [2, 3],
    )
  })
})

describe('scheduleGameLinksToDetail', () => {
  it('links finals (and scored games) to box score', () => {
    assert.equal(scheduleGameLinksToDetail({ id: 1, status: 'final' }), true)
    assert.equal(scheduleGameLinksToDetail({ id: 2, status: 'scheduled' }), false)
    assert.equal(scheduleGameLinksToDetail({ id: 3, status: 'scheduled', home_score: 0 }), true)
    assert.equal(scheduleGameLinksToDetail({ status: 'final' }), false)
  })
})

describe('scheduleEmptyText', () => {
  it('covers empty days, empty seasons, and active filters', () => {
    assert.equal(scheduleEmptyText({ games: [{ id: 1 }] }), null)
    assert.equal(
      scheduleEmptyText({ games: [], availableDates: [], filters: emptyScheduleFilters() }),
      'No games are scheduled in this season yet.',
    )
    assert.equal(
      scheduleEmptyText({
        games: [],
        availableDates: ['2000-04-01'],
        filters: emptyScheduleFilters(),
      }),
      'No games on this day.',
    )
    assert.equal(
      scheduleEmptyText({
        games: [],
        availableDates: ['2000-04-01'],
        filters: emptyScheduleFilters(),
        viewMode: 'upcoming',
      }),
      'No upcoming scheduled games from the current sim day.',
    )
    assert.equal(
      scheduleEmptyText({
        games: [],
        availableDates: ['2000-04-01'],
        filters: { ...emptyScheduleFilters(), leagueId: '1', date: '2000-04-01' },
      }),
      'No games match these filters for the selected day.',
    )
  })
})
