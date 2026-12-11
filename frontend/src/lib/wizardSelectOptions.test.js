import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { FALLBACK_REGIONS, HARDCODED_LEAGUE_TYPE } from './leagueAuthoring.js'
import { PLAYER_POSITIONS } from './playerDirectory.js'
import {
  BEST_OF_GAME_OPTIONS,
  GAMES_PER_PAIR_OPTIONS,
  SERIES_HOME_PATTERN_PRESETS,
  TEAMS_PER_BRACKET_OPTIONS,
} from './stageConfigForm.js'

describe('SIM-452 wizard select option lists', () => {
  it('exports finite best-of and bracket presets', () => {
    assert.ok(BEST_OF_GAME_OPTIONS.includes('7'))
    assert.ok(GAMES_PER_PAIR_OPTIONS.includes('2'))
    assert.ok(TEAMS_PER_BRACKET_OPTIONS.includes('8'))
    assert.ok(SERIES_HOME_PATTERN_PRESETS.some((row) => row.value === 'HHAAHAH'))
    assert.ok(SERIES_HOME_PATTERN_PRESETS.some((row) => row.value === '__custom__'))
  })

  it('reuses player positions and league region catalog', () => {
    assert.ok(PLAYER_POSITIONS.includes('SS'))
    assert.equal(HARDCODED_LEAGUE_TYPE, 'Club')
    assert.ok(FALLBACK_REGIONS.length > 0)
  })
})