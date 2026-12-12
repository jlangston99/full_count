/*
 * FILE GUIDE — stageConfigForm.test.js
 * What this is: Unit tests for structured stage config authoring (SIM-24).
 * What the user sees: N/A — CLI tests for Create/Edit tournament config derivation.
 * API endpoints: Asserts payload shapes matching /api/tournaments stage.config
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  buildStageConfig,
  configFieldsFromConfig,
  defaultConfigFields,
  extractConfigExtra,
  resolveStageConfig,
  RESEED_METRIC_OPTIONS,
  SEEDING_INITIAL_OPTIONS,
  validateStageConfigFields,
} from './stageConfigForm.js'
import { stagesFromApi, stagesToPayload } from './tournamentAuthoring.js'

const ALL_FORMATS = [
  'pool_play',
  'swiss',
  'swiss_pool_race',
  'single_elim',
  'double_elim',
  'triple_elim',
  'best_of_series',
]

describe('stageConfigForm defaults and validation', () => {
  for (const format of ALL_FORMATS) {
    it(`defaultConfigFields covers ${format}`, () => {
      const fields = defaultConfigFields(format)
      assert.equal(validateStageConfigFields(format, fields, [{ name: 'Group A' }]), null)
      const config = buildStageConfig(format, fields, [{ name: 'Group A' }])
      assert.equal(typeof config, 'object')
    })
  }

  it('authors pool finish as one source with a placement option', () => {
    const fields = configFieldsFromConfig('single_elim', {
      seeding: { initial: 'interweave', pool_placement: 'POOL_AVOID' },
    })
    assert.equal(fields.seeding_initial, 'pool_rank')
    assert.equal(fields.seeding_pool_placement, 'POOL_AVOID')
    assert.equal(SEEDING_INITIAL_OPTIONS.includes('interweave'), false)
    assert.equal(SEEDING_INITIAL_OPTIONS.includes('last_round'), false)
    assert.equal(SEEDING_INITIAL_OPTIONS.includes('club_power'), true)
    assert.equal(RESEED_METRIC_OPTIONS.includes('club_power'), true)

    const config = buildStageConfig('single_elim', fields, [])
    assert.deepEqual(config.seeding, {
      initial: 'pool_rank',
      shuffle_within_band: true,
      reseed_each_round: true,
      reseed_metric: 'entry_seed',
      pool_placement: 'POOL_AVOID',
    })
  })

  it('keeps legacy last_round stages loadable without offering that mode to new stages', () => {
    const fields = configFieldsFromConfig('single_elim', {
      seeding: { initial: 'last_round' },
    })
    assert.equal(fields.seeding_initial, 'last_round')
    assert.equal(SEEDING_INITIAL_OPTIONS.includes('last_round'), false)
    const config = buildStageConfig('single_elim', fields, [])
    assert.equal(config.seeding.initial, 'last_round')
  })

  it('pool_play requires named groups and games_per_pair', () => {
    assert.match(
      validateStageConfigFields('pool_play', { games_per_pair: '1' }, []),
      /named group/i,
    )
    assert.match(
      validateStageConfigFields('pool_play', { games_per_pair: '0' }, [{ name: 'A' }]),
      /games per pair/i,
    )
  })

  it('swiss requires rounds and named groups', () => {
    assert.match(
      validateStageConfigFields('swiss', { swiss_rounds: '' }, [{ name: 'A' }]),
      /round/i,
    )
  })

  it('swiss_pool_race defaults and round-trips 4/4', () => {
    const defaults = defaultConfigFields('swiss_pool_race')
    assert.equal(defaults.wins_to_advance, '4')
    assert.equal(defaults.losses_to_eliminate, '4')
    const config = buildStageConfig('swiss_pool_race', defaults, [{ name: 'Race' }])
    assert.equal(config.wins_to_advance, 4)
    assert.equal(config.losses_to_eliminate, 4)
    assert.deepEqual(config.groups, [{ name: 'Race' }])
    const fields = configFieldsFromConfig('swiss_pool_race', config)
    assert.equal(fields.wins_to_advance, '4')
    assert.equal(fields.losses_to_eliminate, '4')
  })

  it('swiss_pool_race strips leftover fixed-swiss rounds from config', () => {
    const config = buildStageConfig(
      'swiss_pool_race',
      { wins_to_advance: '4', losses_to_eliminate: '4' },
      [{ name: 'Main' }],
      { rounds: 1 },
    )
    assert.equal(config.rounds, undefined)
    assert.equal(config.wins_to_advance, 4)
  })

  it('swiss_pool_race requires wins, losses, and named groups', () => {
    assert.match(
      validateStageConfigFields('swiss_pool_race', { wins_to_advance: '4', losses_to_eliminate: '4' }, []),
      /group/i,
    )
    assert.match(
      validateStageConfigFields('swiss_pool_race', { wins_to_advance: '0', losses_to_eliminate: '4' }, [{ name: 'A' }]),
      /wins/i,
    )
  })

  it('bracket rejects even best-of lengths', () => {
    const err = validateStageConfigFields(
      'single_elim',
      {
        team_count: '8',
        seeded: true,
        default_games: '4',
        round_best_of: [],
      },
      [],
    )
    assert.match(err, /odd best-of/i)
  })

  it('best_of_series requires odd series games', () => {
    assert.match(
      validateStageConfigFields('best_of_series', { series_games: '6' }, []),
      /odd best-of/i,
    )
  })
})

describe('buildStageConfig payload schema per format', () => {
  it('pool_play syncs UI group names into config.groups', () => {
    const config = buildStageConfig(
      'pool_play',
      { games_per_pair: '2' },
      [{ name: ' Pool A ' }, { name: '' }, { name: 'Pool B' }],
    )
    assert.deepEqual(config, {
      games_per_pair: 2,
      groups: [{ name: 'Pool A' }, { name: 'Pool B' }],
    })
  })

  it('pool_play Keep groups writes keep_groups true', () => {
    const config = buildStageConfig(
      'pool_play',
      { games_per_pair: '1', keep_groups: true },
      [{ name: 'Group A' }, { name: 'Group B' }],
    )
    assert.equal(config.keep_groups, true)
    assert.deepEqual(config.groups, [{ name: 'Group A' }, { name: 'Group B' }])
  })

  it('pool_play writes ordered tiebreakers and round-trips', () => {
    const ladder = ['h2h', 'run_diff', 'game', 'draw']
    const config = buildStageConfig(
      'pool_play',
      { games_per_pair: '1', tiebreakers: ladder },
      [{ name: 'Group A' }],
    )
    assert.deepEqual(config.tiebreakers, ladder)
    const fields = configFieldsFromConfig('pool_play', config)
    assert.deepEqual(fields.tiebreakers, ladder)
  })

  it('pool_play maps legacy seed to draw', () => {
    const config = buildStageConfig(
      'pool_play',
      { games_per_pair: '1', tiebreakers: ['h2h', 'seed'] },
      [{ name: 'Group A' }],
    )
    assert.deepEqual(config.tiebreakers, ['h2h', 'draw'])
  })

  it('pool_play omits tiebreakers when engine default (null)', () => {
    const config = buildStageConfig(
      'pool_play',
      { games_per_pair: '1', tiebreakers: null },
      [{ name: 'Group A' }],
    )
    assert.equal(config.tiebreakers, undefined)
  })

  it('swiss writes tiebreakers like pool_play', () => {
    const config = buildStageConfig(
      'swiss',
      { swiss_rounds: '5', tiebreakers: ['game', 'draw'] },
      [{ name: 'Swiss A' }],
    )
    assert.deepEqual(config.tiebreakers, ['game', 'draw'])
  })

  it('pool_play preserves pinned team_ids from extra.groups', () => {
    const config = buildStageConfig(
      'pool_play',
      { games_per_pair: '1' },
      [{ name: 'Group A' }, { name: 'Group B' }],
      { groups: [{ name: 'Group A', team_ids: [10, 11] }, { name: 'Group B' }] },
    )
    assert.deepEqual(config.groups, [{ name: 'Group A', team_ids: [10, 11] }, { name: 'Group B' }])
    assert.equal(config.keep_groups, undefined)
  })

  it('swiss syncs groups and rounds', () => {
    const config = buildStageConfig('swiss', { swiss_rounds: '7' }, [{ name: 'Swiss A' }])
    assert.deepEqual(config, {
      rounds: 7,
      groups: [{ name: 'Swiss A' }],
    })
  })

  it('single_elim builds rounds array and drops matchups_by_round', () => {
    const config = buildStageConfig(
      'single_elim',
      {
        team_count: '8',
        seeded: true,
        default_games: '7',
        round_best_of: [
          { round: '1', games: '3' },
          { round: '2', games: '5' },
          { round: '3', games: '7' },
        ],
        seeding_initial: 'last_round',
        seeding_reseed_each_round: true,
        seeding_reseed_metric: 'entry_seed',
        seeding_shuffle_within_band: true,
        seeding_order_band_by_stage_record: false,
        entry_by_finish_rows: [],
      },
      [],
      { matchups_by_round: { 1: 3 }, series_wins: { '1': { '10': 1 } } },
    )
    assert.equal(config.team_count, 8)
    assert.equal(config.seeded, true)
    assert.equal(config.default_games, 7)
    assert.deepEqual(config.rounds, [
      { round: 1, games: 3 },
      { round: 2, games: 5 },
      { round: 3, games: 7 },
    ])
    assert.equal(config.matchups_by_round, undefined)
    assert.deepEqual(config.series_wins, { '1': { '10': 1 } })
    assert.deepEqual(config.seeding, {
      initial: 'last_round',
      shuffle_within_band: true,
      reseed_each_round: true,
      reseed_metric: 'entry_seed',
    })
  })

  it('bracket formats default to Bo7', () => {
    const fields = defaultConfigFields('single_elim')
    assert.equal(fields.default_games, '7')
    assert.equal(fields.seeding_reseed_each_round, false)
    const config = buildStageConfig('single_elim', fields, [])
    assert.equal(config.default_games, 7)
    assert.equal(config.seeding.reseed_each_round, false)
  })

  it('hydrates default_games from rounds when missing', () => {
    const fields = configFieldsFromConfig('single_elim', {
      team_count: 4,
      seeded: true,
      rounds: [
        { round: 1, games: 7 },
        { round: 2, games: 7 },
      ],
    })
    assert.equal(fields.default_games, '7')
  })

  it('double_elim and triple_elim share bracket keys', () => {
    for (const format of ['double_elim', 'triple_elim']) {
      const config = buildStageConfig(
        format,
        { team_count: '16', seeded: false, default_games: '3', round_best_of: [] },
        [],
      )
      assert.equal(config.team_count, 16)
      assert.equal(config.seeded, false)
      assert.equal(config.default_games, 3)
      assert.equal(config.rounds, undefined)
    }
  })

  it('double_elim builds independent bracket + no grand finals flags', () => {
    const config = buildStageConfig(
      'double_elim',
      {
        team_count: '128',
        seeded: true,
        default_games: '1',
        round_best_of: [],
        independent_bracket_count: '16',
        teams_per_bracket: '8',
        no_grand_finals: true,
      },
      [],
    )
    assert.equal(config.independent_bracket_count, 16)
    assert.equal(config.teams_per_bracket, 8)
    assert.equal(config.no_grand_finals, true)
    assert.equal(config.advance_wb_and_lb, true)
    assert.equal(config.team_count, 128)
  })

  it('single_elim and triple_elim build independent brackets without no_grand_finals', () => {
    for (const format of ['single_elim', 'triple_elim']) {
      const config = buildStageConfig(
        format,
        {
          team_count: '16',
          seeded: true,
          default_games: '1',
          round_best_of: [],
          independent_bracket_count: '4',
          teams_per_bracket: '4',
          no_grand_finals: true,
        },
        [],
      )
      assert.equal(config.independent_bracket_count, 4)
      assert.equal(config.teams_per_bracket, 4)
      assert.equal(config.no_grand_finals, undefined)
      assert.equal(config.advance_wb_and_lb, undefined)
      assert.equal(config.team_count, 16)
    }
  })

  it('single_elim hydrates independent fields from config', () => {
    const fields = configFieldsFromConfig('single_elim', {
      team_count: 16,
      independent_bracket_count: 4,
      teams_per_bracket: 4,
    })
    assert.equal(fields.independent_bracket_count, '4')
    assert.equal(fields.teams_per_bracket, '4')
    assert.equal(fields.no_grand_finals, undefined)
  })

  it('single_elim validates teams_per_bracket as power of two', () => {
    assert.match(
      validateStageConfigFields(
        'single_elim',
        {
          team_count: '16',
          seeded: true,
          default_games: '1',
          round_best_of: [],
          independent_bracket_count: '3',
          teams_per_bracket: '4',
        },
        [],
      ),
      /Team count should equal/,
    )
  })

  it('double_elim clears independent flags when bracket count is blank', () => {
    const config = buildStageConfig(
      'double_elim',
      {
        team_count: '8',
        seeded: true,
        default_games: '1',
        round_best_of: [],
        independent_bracket_count: '',
        teams_per_bracket: '8',
        no_grand_finals: false,
      },
      [],
      {
        independent_bracket_count: 16,
        teams_per_bracket: 8,
        no_grand_finals: true,
        advance_wb_and_lb: true,
      },
    )
    assert.equal(config.independent_bracket_count, undefined)
    assert.equal(config.teams_per_bracket, undefined)
    assert.equal(config.no_grand_finals, undefined)
    assert.equal(config.advance_wb_and_lb, undefined)
  })

  it('double_elim hydrates independent fields from config', () => {
    const fields = configFieldsFromConfig('double_elim', {
      team_count: 128,
      independent_bracket_count: 16,
      teams_per_bracket: 8,
      advance_wb_and_lb: true,
    })
    assert.equal(fields.independent_bracket_count, '16')
    assert.equal(fields.teams_per_bracket, '8')
    assert.equal(fields.no_grand_finals, true)
  })

  it('double_elim validates teams_per_bracket as power of two', () => {
    assert.match(
      validateStageConfigFields(
        'double_elim',
        {
          team_count: '48',
          seeded: true,
          default_games: '1',
          round_best_of: [],
          independent_bracket_count: '6',
          teams_per_bracket: '6',
          no_grand_finals: false,
        },
        [],
      ),
      /power of two/i,
    )
  })

  it('best_of_series uses matchups[0].games', () => {
    const config = buildStageConfig('best_of_series', { series_games: '7' }, [])
    assert.deepEqual(config, { matchups: [{ games: 7 }] })
  })
})

describe('Create/Edit hydration round-trips', () => {
  const fixtures = [
    {
      format: 'pool_play',
      config: { games_per_pair: 2, groups: [{ name: 'A' }, { name: 'B' }], keep_groups: true },
      groups: [{ id: 1, name: 'A' }, { id: 2, name: 'B' }],
    },
    {
      format: 'swiss',
      config: { rounds: 5, groups: [{ name: 'Swiss' }] },
      groups: [{ id: 1, name: 'Swiss' }],
    },
    {
      format: 'single_elim',
      config: {
        team_count: 8,
        seeded: true,
        default_games: 1,
        rounds: [
          { round: 1, games: 3 },
          { round: 2, games: 5 },
        ],
      },
      groups: [],
    },
    {
      format: 'double_elim',
      config: {
        team_count: 128,
        seeded: true,
        default_games: 1,
        independent_bracket_count: 16,
        teams_per_bracket: 8,
        no_grand_finals: true,
        advance_wb_and_lb: true,
      },
      groups: [],
    },
    {
      format: 'triple_elim',
      config: { team_count: 8, seeded: true, default_games: 7 },
      groups: [],
    },
    {
      format: 'best_of_series',
      config: { matchups: [{ games: 5 }] },
      groups: [],
    },
  ]

  for (const fixture of fixtures) {
    it(`Edit hydrate + save preserves schema for ${fixture.format}`, () => {
      const apiStages = [
        {
          id: 10,
          stage_number: 1,
          name: `Stage ${fixture.format}`,
          format: fixture.format,
          status: 'pending',
          current_bracket_round: null,
          config: {
            ...fixture.config,
            series_wins: { keep: true },
          },
          groups: fixture.groups,
          advancement_rules: [],
        },
      ]

      const formStages = stagesFromApi(apiStages)
      assert.ok(formStages[0].config_fields)
      assert.equal(formStages[0].config_text, undefined)
      assert.deepEqual(formStages[0].config_extra.series_wins, { keep: true })

      const payload = stagesToPayload(formStages)
      assert.equal(payload[0].format, fixture.format)
      assert.equal(payload[0].config.series_wins.keep, true)

      if (fixture.format === 'pool_play') {
        assert.equal(payload[0].config.games_per_pair, 2)
        assert.deepEqual(payload[0].config.groups, [{ name: 'A' }, { name: 'B' }])
        assert.equal(payload[0].config.keep_groups, true)
        assert.equal(formStages[0].config_fields.keep_groups, true)
      }
      if (fixture.format === 'swiss') {
        assert.equal(payload[0].config.rounds, 5)
        assert.deepEqual(payload[0].config.groups, [{ name: 'Swiss' }])
      }
      if (fixture.format === 'single_elim') {
        assert.deepEqual(payload[0].config.rounds, [
          { round: 1, games: 3 },
          { round: 2, games: 5 },
        ])
      }
      if (fixture.format === 'double_elim') {
        assert.equal(payload[0].config.independent_bracket_count, 16)
        assert.equal(payload[0].config.teams_per_bracket, 8)
        assert.equal(payload[0].config.no_grand_finals, true)
        assert.equal(payload[0].config.advance_wb_and_lb, true)
        assert.equal(formStages[0].config_fields.independent_bracket_count, '16')
        assert.equal(formStages[0].config_fields.no_grand_finals, true)
      }
      if (fixture.format === 'triple_elim') {
        assert.equal(payload[0].config.default_games, 7)
      }
      if (fixture.format === 'best_of_series') {
        assert.deepEqual(payload[0].config.matchups, [{ games: 5 }])
      }
    })
  }

  it('Create path resolveStageConfig matches buildStageConfig', () => {
    const stage = {
      format: 'pool_play',
      config_fields: { games_per_pair: '1' },
      config_extra: {},
      groups: [{ name: 'Group A' }],
    }
    assert.deepEqual(resolveStageConfig(stage), buildStageConfig('pool_play', stage.config_fields, stage.groups))
  })

  it('legacy config_text still resolves for old drafts', () => {
    const stage = {
      format: 'best_of_series',
      config_text: '{"matchups":[{"games":7}]}',
    }
    assert.deepEqual(resolveStageConfig(stage), { matchups: [{ games: 7 }] })
  })

  it('configFieldsFromConfig reads matchups_by_round into round_best_of', () => {
    const fields = configFieldsFromConfig('double_elim', {
      team_count: 8,
      seeded: true,
      matchups_by_round: { 2: 5, 1: 3 },
    })
    assert.deepEqual(fields.round_best_of, [
      { round: '1', games: '3' },
      { round: '2', games: '5' },
    ])
  })

  it('extractConfigExtra keeps runtime keys', () => {
    const extra = extractConfigExtra('single_elim', {
      team_count: 8,
      seeded: true,
      series_wins: { a: 1 },
      loss_counts: { b: 2 },
      me_state: { champion_team_id: 9 },
    })
    assert.deepEqual(extra, {
      series_wins: { a: 1 },
      loss_counts: { b: 2 },
      me_state: { champion_team_id: 9 },
    })
  })

  it('extractConfigExtra treats double_elim independent keys as authored', () => {
    const extra = extractConfigExtra('double_elim', {
      team_count: 128,
      independent_bracket_count: 16,
      teams_per_bracket: 8,
      no_grand_finals: true,
      advance_wb_and_lb: true,
      series_wins: { keep: true },
    })
    assert.equal(extra.independent_bracket_count, undefined)
    assert.equal(extra.teams_per_bracket, undefined)
    assert.equal(extra.no_grand_finals, undefined)
    assert.equal(extra.advance_wb_and_lb, undefined)
    assert.deepEqual(extra.series_wins, { keep: true })
  })

  it('extractConfigExtra treats seeding and play-in keys as authored', () => {
    const extra = extractConfigExtra('double_elim', {
      team_count: 24,
      seeding: { initial: 'last_round', reseed_each_round: false },
      opening_seed_allocation: 'world_cup_pots',
      play_in_byes: 4,
      winners_seeds: 8,
      entry_by_finish: { '1': 'winners' },
      pairing: 'cross_group_play_in',
      home_advantage: 'division_winner',
      avoid_divisional_matchups: true,
      encourage_divisional_matchups: true,
      series_home_pattern: 'HHAAHAH',
      grand_final_games: 1,
      advance_after_round: 1,
      middle_ranks: [1, 2],
      series_wins: { keep: true },
      me_state: { x: 1 },
    })
    assert.equal(extra.seeding, undefined)
    assert.equal(extra.opening_seed_allocation, undefined)
    assert.equal(extra.play_in_byes, undefined)
    assert.equal(extra.winners_seeds, undefined)
    assert.equal(extra.entry_by_finish, undefined)
    assert.equal(extra.pairing, undefined)
    assert.equal(extra.home_advantage, undefined)
    assert.equal(extra.avoid_divisional_matchups, undefined)
    assert.equal(extra.encourage_divisional_matchups, undefined)
    assert.equal(extra.series_home_pattern, undefined)
    assert.equal(extra.grand_final_games, undefined)
    assert.equal(extra.advance_after_round, undefined)
    assert.deepEqual(extra.middle_ranks, [1, 2])
    assert.deepEqual(extra.series_wins, { keep: true })
    assert.deepEqual(extra.me_state, { x: 1 })
  })
})

describe('SIM-208 World Cup / GAC-like stage config authoring', () => {
  it('World Cup Stage 3 hydrates opening pots + reseed distinct from seeded', () => {
    const fields = configFieldsFromConfig('double_elim', {
      team_count: 24,
      seeded: true,
      default_games: 1,
      grand_final_games: 1,
      independent_bracket_count: 6,
      teams_per_bracket: 4,
      opening_seed_allocation: 'world_cup_pots',
      seeding: {
        initial: 'last_round',
        order_band_by_stage_record: true,
        reseed_each_round: false,
        reseed_metric: 'entry_seed',
        shuffle_within_band: true,
      },
      series_wins: { runtime: true },
    })
    assert.equal(fields.seeded, true)
    assert.equal(fields.seeding_reseed_each_round, false)
    assert.equal(fields.seeding_order_band_by_stage_record, true)
    assert.equal(fields.opening_seed_allocation, 'world_cup_pots')
    assert.equal(fields.grand_final_games, '1')
    assert.equal(fields.independent_bracket_count, '6')
    assert.equal(fields.teams_per_bracket, '4')

    const rebuilt = buildStageConfig('double_elim', fields, [], { series_wins: { runtime: true } })
    assert.equal(rebuilt.opening_seed_allocation, 'world_cup_pots')
    assert.equal(rebuilt.grand_final_games, 1)
    assert.equal(rebuilt.seeding.reseed_each_round, false)
    assert.equal(rebuilt.seeding.order_band_by_stage_record, true)
    assert.equal(rebuilt.seeded, true)
    assert.deepEqual(rebuilt.series_wins, { runtime: true })
  })

  it('triple elim entry_by_finish middle path + middle_seeds round-trips', () => {
    const fields = configFieldsFromConfig('triple_elim', {
      team_count: 8,
      seeded: true,
      default_games: 1,
      winners_seeds: 4,
      middle_seeds: 2,
      entry_by_finish: {
        '1': 'winners',
        '2': 'middle',
        '3': 'losers',
        '4': 'losers',
      },
      seeding: { initial: 'split_bracket', reseed_each_round: true, reseed_metric: 'entry_seed' },
    })
    assert.equal(fields.winners_seeds, '4')
    assert.equal(fields.middle_seeds, '2')
    assert.deepEqual(fields.entry_by_finish_rows, [
      { rank: '1', path: 'winners' },
      { rank: '2', path: 'middle' },
      { rank: '3', path: 'losers' },
      { rank: '4', path: 'losers' },
    ])
    assert.equal(validateStageConfigFields('triple_elim', fields, []), null)

    const payload = buildStageConfig('triple_elim', fields, [])
    assert.equal(payload.winners_seeds, 4)
    assert.equal(payload.middle_seeds, 2)
    assert.deepEqual(payload.entry_by_finish, {
      '1': 'winners',
      '2': 'middle',
      '3': 'losers',
      '4': 'losers',
    })

    const deFields = configFieldsFromConfig('double_elim', {
      winners_seeds: 4,
      middle_seeds: 2,
      entry_by_finish: { '1': 'winners', '2': 'middle', '3': 'losers' },
    })
    assert.equal(deFields.middle_seeds, '')
    assert.deepEqual(deFields.entry_by_finish_rows, [
      { rank: '1', path: 'winners' },
      { rank: '2', path: 'losers' },
      { rank: '3', path: 'losers' },
    ])
    const dePayload = buildStageConfig('double_elim', deFields, [])
    assert.equal(dePayload.middle_seeds, undefined)
    assert.deepEqual(dePayload.entry_by_finish, {
      '1': 'winners',
      '2': 'losers',
      '3': 'losers',
    })
  })

  it('SIM-367 infers winners_seeds when 5/6 map to losers and winners_seeds is blank', () => {
    const fields = configFieldsFromConfig('double_elim', {
      team_count: 6,
      seeded: true,
      default_games: 1,
      seeding: { initial: 'split_bracket', reseed_each_round: true, reseed_metric: 'entry_seed' },
      entry_by_finish: {
        '1': 'winners',
        '2': 'winners',
        '3': 'winners',
        '4': 'winners',
        '5': 'losers',
        '6': 'losers',
      },
    })
    assert.equal(fields.winners_seeds, '')
    assert.deepEqual(
      fields.entry_by_finish_rows.map((row) => [row.rank, row.path]),
      [
        ['1', 'winners'],
        ['2', 'winners'],
        ['3', 'winners'],
        ['4', 'winners'],
        ['5', 'losers'],
        ['6', 'losers'],
      ],
    )
    const payload = buildStageConfig('double_elim', fields, [])
    assert.equal(payload.winners_seeds, 4)
    assert.deepEqual(payload.entry_by_finish, {
      '1': 'winners',
      '2': 'winners',
      '3': 'winners',
      '4': 'winners',
      '5': 'losers',
      '6': 'losers',
    })
  })

  it('Euro-like split entry + play-in advance_after_round round-trips', () => {
    const fields = configFieldsFromConfig('single_elim', {
      team_count: 16,
      seeded: true,
      default_games: 7,
      pairing: 'cross_group_play_in',
      advance_after_round: 1,
      middle_ranks: [5, 6, 7, 8],
      bottom_ranks: [9, 10, 11, 12],
    })
    assert.equal(fields.pairing, 'cross_group_play_in')
    assert.equal(fields.advance_after_round, '1')

    const bracketFields = configFieldsFromConfig('double_elim', {
      team_count: 16,
      seeded: true,
      default_games: 7,
      winners_seeds: 8,
      entry_by_finish: { '1': 'winners', '2': 'winners', '3': 'winners', '4': 'winners' },
      seeding: { initial: 'split_bracket', reseed_each_round: true, reseed_metric: 'entry_seed' },
    })
    assert.equal(bracketFields.winners_seeds, '8')
    assert.equal(bracketFields.seeding_initial, 'split_bracket')
    assert.deepEqual(bracketFields.entry_by_finish_rows, [
      { rank: '1', path: 'winners' },
      { rank: '2', path: 'winners' },
      { rank: '3', path: 'winners' },
      { rank: '4', path: 'winners' },
    ])

    const playInPayload = buildStageConfig(
      'single_elim',
      fields,
      [],
      { middle_ranks: [5, 6, 7, 8], bottom_ranks: [9, 10, 11, 12] },
    )
    assert.equal(playInPayload.pairing, 'cross_group_play_in')
    assert.equal(playInPayload.advance_after_round, 1)
    assert.deepEqual(playInPayload.middle_ranks, [5, 6, 7, 8])
    assert.deepEqual(playInPayload.bottom_ranks, [9, 10, 11, 12])

    const bracketPayload = buildStageConfig('double_elim', bracketFields, [])
    assert.equal(bracketPayload.winners_seeds, 8)
    assert.deepEqual(bracketPayload.entry_by_finish, {
      '1': 'winners',
      '2': 'winners',
      '3': 'winners',
      '4': 'winners',
    })
    assert.equal(bracketPayload.seeding.initial, 'split_bracket')
  })

  it('GAC-like home advantage + league standing reseed round-trips', () => {
    const fields = configFieldsFromConfig('single_elim', {
      team_count: 16,
      seeded: true,
      home_advantage: 'better_record_after_round1',
      avoid_divisional_matchups: true,
      series_home_pattern: 'HHAAHAH',
      seeding: {
        initial: 'league_standing',
        reseed_each_round: true,
        reseed_metric: 'league_standing',
      },
      rounds: [
        { round: 1, games: 7 },
        { round: 2, games: 7 },
      ],
    })
    assert.equal(fields.home_advantage, 'better_record_after_round1')
    assert.equal(fields.divisional_matchups, 'avoid')
    assert.equal(fields.series_home_pattern, 'HHAAHAH')
    assert.equal(fields.seeding_initial, 'league_standing')
    assert.equal(fields.seeding_reseed_metric, 'league_standing')
    assert.equal(fields.seeding_reseed_each_round, true)

    const config = buildStageConfig('single_elim', fields, [])
    assert.equal(config.home_advantage, 'better_record_after_round1')
    assert.equal(config.avoid_divisional_matchups, true)
    assert.equal(config.series_home_pattern, 'HHAAHAH')
    assert.equal(config.seeding.reseed_metric, 'league_standing')
  })

  it('encourage divisional matchups round-trips and clears avoid', () => {
    const fields = configFieldsFromConfig('single_elim', {
      team_count: 8,
      seeded: true,
      encourage_divisional_matchups: true,
    })
    assert.equal(fields.divisional_matchups, 'encourage')
    const config = buildStageConfig('single_elim', fields, [])
    assert.equal(config.encourage_divisional_matchups, true)
    assert.equal(config.avoid_divisional_matchups, undefined)
  })

  it('WAC-like play_in_byes round-trips and validates series home pattern', () => {
    const fields = configFieldsFromConfig('single_elim', {
      team_count: 12,
      seeded: true,
      play_in_byes: 4,
      seeding: { initial: 'last_round', reseed_each_round: true },
    })
    assert.equal(fields.play_in_byes, '4')
    const config = buildStageConfig('single_elim', fields, [])
    assert.equal(config.play_in_byes, 4)

    assert.match(
      validateStageConfigFields(
        'single_elim',
        {
          ...fields,
          series_home_pattern: 'HXAH',
        },
        [],
      ),
      /H and A/i,
    )
  })

  it('Edit hydrate + save preserves World Cup Stage 3 catalog keys', () => {
    const apiStages = [
      {
        id: 30,
        stage_number: 3,
        name: 'Playoff Brackets',
        format: 'double_elim',
        status: 'pending',
        current_bracket_round: null,
        config: {
          team_count: 24,
          seeded: true,
          default_games: 1,
          grand_final_games: 1,
          independent_bracket_count: 6,
          teams_per_bracket: 4,
          opening_seed_allocation: 'world_cup_pots',
          seeding: {
            initial: 'last_round',
            order_band_by_stage_record: true,
            reseed_each_round: false,
            reseed_metric: 'entry_seed',
            shuffle_within_band: true,
          },
          series_wins: { keep: true },
          me_slot: { a: 1 },
        },
        groups: [],
        advancement_rules: [],
      },
    ]
    const formStages = stagesFromApi(apiStages)
    assert.equal(formStages[0].config_fields.opening_seed_allocation, 'world_cup_pots')
    assert.equal(formStages[0].config_fields.seeding_reseed_each_round, false)
    assert.equal(formStages[0].config_fields.seeded, true)
    assert.deepEqual(formStages[0].config_extra.series_wins, { keep: true })
    assert.deepEqual(formStages[0].config_extra.me_slot, { a: 1 })

    const payload = stagesToPayload(formStages)
    assert.equal(payload[0].config.opening_seed_allocation, 'world_cup_pots')
    assert.equal(payload[0].config.grand_final_games, 1)
    assert.equal(payload[0].config.seeding.reseed_each_round, false)
    assert.equal(payload[0].config.seeding.order_band_by_stage_record, true)
    assert.equal(payload[0].config.seeded, true)
    assert.equal(payload[0].config.series_wins.keep, true)
    assert.equal(payload[0].config.me_slot.a, 1)
  })
})
