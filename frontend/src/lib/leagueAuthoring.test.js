/*
 * FILE GUIDE — leagueAuthoring.test.js
 * What this is: Unit tests for Create/Edit league schedule validation (SIM-217).
 * What the user sees: N/A — CLI tests for opponent-class game count rules.
 * API endpoints: Asserts validateLeagueForm parity with validateSchedule on counts.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  OPPONENT_CLASS_COUNT_DEFAULTS,
  applyScheduleUpdate,
  buildLeagueMetadataPatch,
  buildPlayoffPayload,
  buildSchedulePatch,
  defaultPlayoffsState,
  defaultScheduleState,
  formFromLeagueCloneTemplate,
  leaguePlayoffUsesSubleaguePods,
  playoffsFromLeague,
  splitWildcardSpots,
  validateLeagueForm,
  validatePlayoffs,
  validateSchedule,
} from './leagueAuthoring.js'

function minimalValidForm(scheduleOverrides = {}) {
  return {
    basic: {
      name: 'Test League',
      abbreviation: 'TL',
      region: 'Pacific',
      level: '1',
      logo_path: '',
      color_primary: '',
      color_secondary: '',
      uses_dh: true,
      prestige: '5',
    },
    schedule: {
      config_type: 'by_opponent_class',
      total_games: '162',
      games_vs_division: '12',
      games_vs_same_subleague: '6',
      games_vs_other_subleague: '0',
      ...scheduleOverrides,
    },
    subleagues: [{ id: 'subleague-1', name: '', divisions: [{ id: 'division-1', name: '' }] }],
    teams: [
      {
        id: 'team-1',
        name: 'Test City',
        nick_name: 'Tests',
        abbreviation: 'TST',
        country: 'United States',
        city: '',
        subleague: '',
        division: '',
        logo_path: '',
        color_primary: '',
        color_secondary: '',
      },
    ],
    playoffs: defaultPlayoffsState(),
  }
}

describe('SIM-217 opponent-class schedule validation', () => {
  it('Create accepts 12/6/0 opponent-class counts', () => {
    assert.equal(validateLeagueForm(minimalValidForm()), null)
    assert.equal(validateSchedule(minimalValidForm().schedule), null)
  })

  it('Create accepts 0/0/0 opponent-class counts', () => {
    const form = minimalValidForm({
      games_vs_division: '0',
      games_vs_same_subleague: '0',
      games_vs_other_subleague: '0',
    })
    assert.equal(validateLeagueForm(form), null)
    assert.equal(validateSchedule(form.schedule), null)
  })

  it('Create rejects blank opponent-class counts', () => {
    const form = minimalValidForm({ games_vs_other_subleague: '' })
    const message =
      'Fill in the division, same-subleague, and other-subleague game counts for the opponent-class schedule.'
    assert.equal(validateLeagueForm(form), message)
    assert.equal(validateSchedule(form.schedule), message)
  })

  it('seeds blank opponent-class counts when switching modes', () => {
    const seeded = applyScheduleUpdate(defaultScheduleState(), 'config_type', 'by_opponent_class')
    assert.equal(seeded.config_type, 'by_opponent_class')
    assert.equal(seeded.games_vs_division, OPPONENT_CLASS_COUNT_DEFAULTS.games_vs_division)
    assert.equal(seeded.games_vs_same_subleague, OPPONENT_CLASS_COUNT_DEFAULTS.games_vs_same_subleague)
    assert.equal(seeded.games_vs_other_subleague, OPPONENT_CLASS_COUNT_DEFAULTS.games_vs_other_subleague)
  })

  it('does not overwrite existing opponent-class counts when switching modes', () => {
    const seeded = applyScheduleUpdate(
      {
        ...defaultScheduleState(),
        games_vs_division: '4',
        games_vs_same_subleague: '2',
        games_vs_other_subleague: '0',
      },
      'config_type',
      'by_opponent_class',
    )
    assert.equal(seeded.games_vs_division, '4')
    assert.equal(seeded.games_vs_same_subleague, '2')
    assert.equal(seeded.games_vs_other_subleague, '0')
  })

  it('SIM-418: opponent-class patch keeps optional total_games', () => {
    const withTotal = buildSchedulePatch({
      config_type: 'by_opponent_class',
      total_games: '100',
      games_vs_division: '10',
      games_vs_same_subleague: '5',
      games_vs_other_subleague: '0',
    })
    assert.equal(withTotal.total_games, 100)
    assert.equal(withTotal.games_vs_division, 10)

    const exact = buildSchedulePatch({
      config_type: 'by_opponent_class',
      total_games: '',
      games_vs_division: '10',
      games_vs_same_subleague: '5',
      games_vs_other_subleague: '0',
    })
    assert.equal(exact.total_games, undefined)
  })

  it('SIM-418: blank total is valid for opponent-class mode', () => {
    const form = minimalValidForm({ total_games: '' })
    assert.equal(validateSchedule(form.schedule), null)
    assert.equal(validateLeagueForm(form), null)
  })
})

describe('GAC table berth without playoffs', () => {
  it('hydrates the GAC table toggle when playoffs are off', () => {
    const playoffs = playoffsFromLeague({
      playoff: { enabled: false, gac_berth: { enabled: true, spots: 2 } },
    })
    assert.equal(playoffs.enabled, false)
    assert.equal(playoffs.gac_berth_enabled, true)
    assert.equal(playoffs.gac_berth_spots, '2')
  })

  it('sends gac_berth on metadata patch with playoffs off', () => {
    const payload = buildLeagueMetadataPatch({
      basic: {
        name: 'No Playoff League',
        abbreviation: 'NPL',
        region: 'Pacific',
        level: '1',
        logo_path: '',
        color_primary: '',
        color_secondary: '',
        uses_dh: true,
        prestige: '5',
      },
      relegationRules: [],
      leagues: [],
      structure: [{ name: 'Main', divisions: [{ name: 'Main' }] }],
      playoffs: {
        ...defaultPlayoffsState(),
        gac_berth_enabled: true,
        gac_berth_spots: '1',
      },
    })
    assert.equal(payload.playoff.enabled, false)
    assert.deepEqual(payload.playoff.gac_berth, { enabled: true, spots: 1 })
  })
})

describe('division-game playoff standings', () => {
  it('persists and hydrates the division-winner basis', () => {
    const playoff = {
      ...defaultPlayoffsState(),
      enabled: true,
      mode: 'division_winners_wildcards',
      wildcard_spots: '2',
      division_standings_basis: 'division_games',
    }

    assert.equal(buildPlayoffPayload(playoff).division_standings_basis, 'division_games')
    assert.equal(
      playoffsFromLeague({
        playoff: {
          enabled: true,
          mode: 'division_winners_wildcards',
          division_standings_basis: 'division_games',
        },
      }).division_standings_basis,
      'division_games',
    )
    assert.equal(defaultPlayoffsState().division_standings_basis, 'overall')
  })
})

describe('SIM-338 subleague wildcards + pods', () => {
  it('splits wildcards evenly with R2 remainder', () => {
    assert.deepEqual(splitWildcardSpots(4, 2), [2, 2])
    assert.deepEqual(splitWildcardSpots(3, 2), [2, 1])
    assert.deepEqual(splitWildcardSpots(3, 3), [1, 1, 1])
  })

  it('gates 2/4 subleague pods on equal power-of-two pods', () => {
    assert.equal(leaguePlayoffUsesSubleaguePods(2, 4), true)
    assert.equal(leaguePlayoffUsesSubleaguePods(2, 8), true)
    assert.equal(leaguePlayoffUsesSubleaguePods(4, 8), true)
    assert.equal(leaguePlayoffUsesSubleaguePods(3, 8), false)
    assert.equal(leaguePlayoffUsesSubleaguePods(4, 4), false)
  })

  it('rejects uneven invitees per subleague when pods apply', () => {
    // 3+1 winners + 4 wildcards (2 each) → field 8, but pods would be 5 vs 3.
    const structure = [
      { name: 'AL', divisions: [{ name: 'East' }, { name: 'West' }, { name: 'Central' }] },
      { name: 'NL', divisions: [{ name: 'East' }] },
    ]
    const error = validatePlayoffs(
      {
        ...defaultPlayoffsState(),
        enabled: true,
        mode: 'division_winners_wildcards',
        wildcard_spots: '4',
        series_length: '7',
      },
      structure,
    )
    assert.match(error || '', /each subleague needs/)
  })
})

describe('divisional matchup pairing flags', () => {
  it('sends avoid and encourage as exclusive playoff flags', () => {
    const avoid = buildPlayoffPayload({
      ...defaultPlayoffsState(),
      enabled: true,
      divisional_matchups: 'avoid',
    })
    assert.equal(avoid.avoid_divisional_matchups, true)
    assert.equal(avoid.encourage_divisional_matchups, false)

    const encourage = buildPlayoffPayload({
      ...defaultPlayoffsState(),
      enabled: true,
      divisional_matchups: 'encourage',
    })
    assert.equal(encourage.avoid_divisional_matchups, false)
    assert.equal(encourage.encourage_divisional_matchups, true)
  })

  it('hydrates avoid over encourage when both flags are set', () => {
    const playoffs = playoffsFromLeague({
      playoff: {
        enabled: true,
        mode: 'top_n',
        top_n: 4,
        avoid_divisional_matchups: true,
        encourage_divisional_matchups: true,
      },
    })
    assert.equal(playoffs.divisional_matchups, 'avoid')
  })
})

describe('playoff seeding order (SIM-360)', () => {
  it('defaults to winners_first and round-trips league_standing', () => {
    assert.equal(defaultPlayoffsState().seeding_order, 'winners_first')

    const winners = buildPlayoffPayload({
      ...defaultPlayoffsState(),
      enabled: true,
    })
    assert.equal(winners.seeding_order, 'winners_first')

    const standing = buildPlayoffPayload({
      ...defaultPlayoffsState(),
      enabled: true,
      seeding_order: 'league_standing',
    })
    assert.equal(standing.seeding_order, 'league_standing')

    const hydrated = playoffsFromLeague({
      playoff: {
        enabled: true,
        mode: 'division_winners_wildcards',
        wildcard_spots: 2,
        seeding_order: 'league_standing',
      },
    })
    assert.equal(hydrated.seeding_order, 'league_standing')
  })
})

describe('league clone template form', () => {
  it('keeps placeholder rows blank and can swap in club identity', () => {
    const form = formFromLeagueCloneTemplate({
      name: 'Pacific League',
      abbreviation: 'PL',
      region: 'Japan',
      type: 'Club',
      level: '1',
      uses_dh: true,
      schedule: { config_type: 'total_games', total_games: 143 },
      subleagues: [{ name: 'Main', divisions: [{ name: 'East' }, { name: 'West' }] }],
      teams: [
        { name: '', nick_name: '', abbreviation: '', country: '', city: '', subleague: 'Main', division: 'East' },
        { name: '', nick_name: '', abbreviation: '', country: '', city: '', subleague: 'Main', division: 'West' },
      ],
      playoff: { enabled: false },
      max_teams_per_division: 6,
    })
    assert.equal(form.basic.name, 'Pacific League')
    assert.equal(form.basic.max_teams_per_division, '6')
    assert.equal(form.schedule.total_games, '143')
    assert.equal(form.subleagues[0].divisions.length, 2)
    assert.equal(form.teams[0].name, '')
    assert.equal(form.teams[0].division, 'East')
    assert.equal(form.teams[1].division, 'West')

    const copied = formFromLeagueCloneTemplate({
      ...form,
      name: 'Pacific League',
      abbreviation: 'PL',
      region: 'Japan',
      teams: [
        {
          name: 'Osaka',
          nick_name: 'Tigers',
          abbreviation: 'OSK',
          country: 'Japan',
          city: 'Osaka',
          subleague: 'Main',
          division: 'East',
        },
      ],
    })
    assert.equal(copied.teams[0].name, 'Osaka')
    assert.equal(copied.teams[0].nick_name, 'Tigers')
    assert.equal(copied.teams[0].id == null, false)
  })
})
