/*
 * FILE GUIDE — rulePack.js
 * What this is: Shared on-field rule pack shape, built-in presets, and form helpers (SIM-293 / SIM-301).
 * What the user sees: Adjustable rules and saved presets on league, tournament, and world screens.
 * API endpoints: Pack fields match League columns and World/Tournament rule_pack JSON.
 */

export const RULE_PACK_PRESETS = [
  {
    id: 'mlb_2024',
    label: 'MLB 2024',
    custom: false,
    pack: {
      regulation_innings: 9,
      uses_dh: true,
      pitchers_hit: false,
      extra_inning_ghost_runner: true,
      ghost_runner_from_inning: 10,
      ghost_steps: [{ from_inning: 10, bases: [2] }],
      mercy_rule_enabled: false,
      mercy_rule_after_inning: 7,
      mercy_rule_run_diff: 10,
      mercy_walkoff: true,
      mercy_steps: [],
      tie_after_inning: 0,
      tied_game_result: 'play_on',
    },
  },
  {
    id: 'amateur_7_mercy',
    label: 'Amateur 7-inning mercy',
    custom: false,
    pack: {
      regulation_innings: 7,
      uses_dh: true,
      pitchers_hit: false,
      extra_inning_ghost_runner: false,
      ghost_runner_from_inning: 8,
      ghost_steps: [],
      mercy_rule_enabled: true,
      mercy_rule_after_inning: 5,
      mercy_rule_run_diff: 10,
      mercy_walkoff: true,
      mercy_steps: [{ after_inning: 5, run_diff: 10 }],
      tie_after_inning: 0,
      tied_game_result: 'play_on',
    },
  },
  {
    id: 'wbc_extras',
    label: 'WBC extra innings',
    custom: false,
    pack: {
      regulation_innings: 9,
      uses_dh: true,
      pitchers_hit: false,
      extra_inning_ghost_runner: true,
      ghost_runner_from_inning: 11,
      ghost_steps: [{ from_inning: 11, bases: [2] }],
      mercy_rule_enabled: false,
      mercy_rule_after_inning: 7,
      mercy_rule_run_diff: 10,
      mercy_walkoff: true,
      mercy_steps: [],
      tie_after_inning: 0,
      tied_game_result: 'play_on',
    },
  },
  {
    id: 'extra_inning_ladder',
    label: 'Extra-inning ladder',
    custom: false,
    pack: {
      regulation_innings: 9,
      uses_dh: true,
      pitchers_hit: false,
      extra_inning_ghost_runner: true,
      ghost_runner_from_inning: 10,
      ghost_steps: [
        { from_inning: 10, bases: [1] },
        { from_inning: 11, bases: [2] },
        { from_inning: 12, bases: [3] },
        { from_inning: 13, bases: [1, 2] },
        { from_inning: 14, bases: [2, 3] },
        { from_inning: 15, bases: [1, 2, 3] },
      ],
      mercy_rule_enabled: true,
      mercy_rule_after_inning: 3,
      mercy_rule_run_diff: 20,
      mercy_walkoff: true,
      mercy_steps: [
        { after_inning: 3, run_diff: 20 },
        { after_inning: 4, run_diff: 15 },
        { after_inning: 6, run_diff: 10 },
        { after_inning: 7, run_diff: 8 },
      ],
      tie_after_inning: 15,
      tied_game_result: 'tie',
    },
  },
]

const BASE_LABELS = { 1: '1st', 2: '2nd', 3: '3rd' }

const SIM301_DEFAULTS = {
  roster_limit_mode: 'total',
  active_roster_min: '0',
  active_roster_max: '0',
  active_pitchers_min: '0',
  active_pitchers_max: '0',
  active_hitters_min: '0',
  active_hitters_max: '0',
  reserve_roster_max: '0',
  constant_ballpark: false,
  league_ballpark_id: '',
  balls_for_walk: '4',
  strikes_for_strikeout: '3',
  max_pitches_per_game: '0',
  min_batters_faced: '0',
  pitcher_reentry: 'banned',
  lose_dh_when_starter_leaves: false,
  drop_third_strike: false,
  defense_shape: 'standard',
}

function copySteps(steps) {
  if (!Array.isArray(steps)) return []
  return steps.map((step) => ({ ...step, bases: Array.isArray(step.bases) ? [...step.bases] : [] }))
}

function formInt(value, fallback) {
  if (value == null || value === '') return String(fallback)
  return String(value)
}

/**
 * Form state for the pack. Missing mercy walk-off stays on (SIM-247 behavior).
 */
export function rulePackFormFields(pack) {
  const source = pack || {}
  const ghostSteps = copySteps(source.ghost_steps)
  const mercySteps = Array.isArray(source.mercy_steps)
    ? source.mercy_steps.map((step) => ({
        after_inning: step.after_inning != null ? String(step.after_inning) : '7',
        run_diff: step.run_diff != null ? String(step.run_diff) : '10',
      }))
    : []
  return {
    regulation_innings: source.regulation_innings != null ? String(source.regulation_innings) : '9',
    uses_dh: source.uses_dh !== false,
    pitchers_hit: Boolean(source.pitchers_hit),
    extra_inning_ghost_runner: Boolean(source.extra_inning_ghost_runner),
    ghost_runner_from_inning:
      source.ghost_runner_from_inning != null ? String(source.ghost_runner_from_inning) : '10',
    ghost_steps: ghostSteps.map((step) => ({
      from_inning: step.from_inning != null ? String(step.from_inning) : '10',
      bases: (step.bases || []).map((base) => Number(base)),
    })),
    mercy_rule_enabled: Boolean(source.mercy_rule_enabled),
    mercy_rule_after_inning:
      source.mercy_rule_after_inning != null ? String(source.mercy_rule_after_inning) : '7',
    mercy_rule_run_diff: source.mercy_rule_run_diff != null ? String(source.mercy_rule_run_diff) : '10',
    mercy_walkoff: source.mercy_walkoff !== false,
    mercy_steps: mercySteps,
    tie_after_inning: source.tie_after_inning != null ? String(source.tie_after_inning) : '0',
    tied_game_result: source.tied_game_result === 'tie' || source.tied_game_result === 'replay'
      ? source.tied_game_result
      : 'play_on',
    roster_limit_mode: source.roster_limit_mode === 'split' ? 'split' : 'total',
    active_roster_min: formInt(source.active_roster_min, 0),
    active_roster_max: formInt(source.active_roster_max, 0),
    active_pitchers_min: formInt(source.active_pitchers_min, 0),
    active_pitchers_max: formInt(source.active_pitchers_max, 0),
    active_hitters_min: formInt(source.active_hitters_min, 0),
    active_hitters_max: formInt(source.active_hitters_max, 0),
    reserve_roster_max: formInt(source.reserve_roster_max, 0),
    constant_ballpark: Boolean(source.constant_ballpark),
    league_ballpark_id:
      source.league_ballpark_id != null && source.league_ballpark_id !== ''
        ? String(source.league_ballpark_id)
        : '',
    balls_for_walk: formInt(source.balls_for_walk, 4),
    strikes_for_strikeout: formInt(source.strikes_for_strikeout, 3),
    max_pitches_per_game: formInt(source.max_pitches_per_game, 0),
    min_batters_faced: formInt(source.min_batters_faced, 0),
    pitcher_reentry: source.pitcher_reentry === 'allowed' ? 'allowed' : 'banned',
    lose_dh_when_starter_leaves: Boolean(source.lose_dh_when_starter_leaves),
    drop_third_strike: Boolean(source.drop_third_strike),
    defense_shape:
      source.defense_shape === 'four_outfield' || source.defense_shape === 'five_infield'
        ? source.defense_shape
        : 'standard',
  }
}

/**
 * JSON body for league columns, tournament.rule_pack, or world settings.
 */
export function rulePackToApi(form) {
  const fields = rulePackFormFields(form)
  const ghostSteps = fields.ghost_steps
    .map((step) => ({
      from_inning: Number(step.from_inning),
      bases: [...new Set((step.bases || []).map((base) => Number(base)).filter((base) => base >= 1 && base <= 3))],
    }))
    .filter((step) => step.bases.length > 0)
  const mercySteps = fields.mercy_steps
    .map((step) => ({
      after_inning: Number(step.after_inning),
      run_diff: Number(step.run_diff),
    }))
    .filter((step) => Number.isFinite(step.after_inning) && Number.isFinite(step.run_diff))
  const parkId = Number(fields.league_ballpark_id)
  return {
    regulation_innings: Number(fields.regulation_innings),
    uses_dh: Boolean(fields.uses_dh),
    pitchers_hit: Boolean(fields.pitchers_hit),
    extra_inning_ghost_runner: Boolean(fields.extra_inning_ghost_runner),
    ghost_runner_from_inning: Number(fields.ghost_runner_from_inning),
    ghost_steps: ghostSteps,
    mercy_rule_enabled: Boolean(fields.mercy_rule_enabled),
    mercy_rule_after_inning: Number(fields.mercy_rule_after_inning),
    mercy_rule_run_diff: Number(fields.mercy_rule_run_diff),
    mercy_walkoff: fields.mercy_walkoff !== false,
    mercy_steps: mercySteps,
    tie_after_inning: Number(fields.tie_after_inning) || 0,
    tied_game_result: fields.tied_game_result,
    roster_limit_mode: fields.roster_limit_mode,
    active_roster_min: Number(fields.active_roster_min) || 0,
    active_roster_max: Number(fields.active_roster_max) || 0,
    active_pitchers_min: Number(fields.active_pitchers_min) || 0,
    active_pitchers_max: Number(fields.active_pitchers_max) || 0,
    active_hitters_min: Number(fields.active_hitters_min) || 0,
    active_hitters_max: Number(fields.active_hitters_max) || 0,
    reserve_roster_max: Number(fields.reserve_roster_max) || 0,
    constant_ballpark: Boolean(fields.constant_ballpark),
    league_ballpark_id: Number.isFinite(parkId) && parkId > 0 ? parkId : null,
    balls_for_walk: Number(fields.balls_for_walk) || 4,
    strikes_for_strikeout: Number(fields.strikes_for_strikeout) || 3,
    max_pitches_per_game: Number(fields.max_pitches_per_game) || 0,
    min_batters_faced: Number(fields.min_batters_faced) || 0,
    pitcher_reentry: fields.pitcher_reentry,
    lose_dh_when_starter_leaves: Boolean(fields.lose_dh_when_starter_leaves),
    drop_third_strike: Boolean(fields.drop_third_strike),
    defense_shape: fields.defense_shape,
  }
}

function basesLabel(bases) {
  return (bases || []).map((base) => BASE_LABELS[base] || String(base)).join('+') || 'none'
}

/**
 * One-line summary of the pack a tournament inherits when it has no override.
 */
export function describeRulePack(pack) {
  const fields = rulePackFormFields(pack)
  const dh = fields.uses_dh
    ? fields.pitchers_hit
      ? 'DH + pitcher hits (10)'
      : 'DH'
    : 'pitcher hits'
  let ghost = 'no ghost runner'
  if (fields.extra_inning_ghost_runner) {
    ghost = fields.ghost_steps.length
      ? `ghost ${fields.ghost_steps.map((step) => `${basesLabel(step.bases)}/${step.from_inning}`).join(', ')}`
      : `ghost from ${fields.ghost_runner_from_inning}`
  }
  let mercy = 'no mercy'
  if (fields.mercy_rule_enabled) {
    mercy = fields.mercy_steps.length
      ? `mercy ${fields.mercy_steps.map((step) => `${step.run_diff} after ${step.after_inning}`).join(', ')}`
      : `mercy ${fields.mercy_rule_run_diff} after inning ${fields.mercy_rule_after_inning}`
  }
  const tie = Number(fields.tie_after_inning) > 0
    ? `${fields.tied_game_result === 'replay' ? 'replay' : 'tie'} after ${fields.tie_after_inning}`
    : 'play to a winner'
  const counts = `${fields.balls_for_walk}/${fields.strikes_for_strikeout} count`
  const shape =
    fields.defense_shape === 'four_outfield'
      ? '4 OF'
      : fields.defense_shape === 'five_infield'
        ? '5 IF'
        : 'std defense'
  return `${fields.regulation_innings} innings · ${dh} · ${ghost} · ${mercy} · ${tie} · ${counts} · ${shape}`
}

export { SIM301_DEFAULTS }
