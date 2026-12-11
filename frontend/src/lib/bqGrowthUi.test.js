import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { describe, it } from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  builtinLadderRows,
  commissionerLadderRows,
  freezeBqGrowthPatch,
  groupBuiltinLadderRows,
  hasBqGrowthPresetControl,
  isBqGrowthFrozen,
  isBqUseBuiltins,
  unfreezeBqGrowthPatch,
} from './bqGrowthUi.js'

const here = dirname(fileURLToPath(import.meta.url))

const SAMPLE = [
  { key: 'elo_1600', label: 'National-team Elo 1600', builtin: true, kind: 'elo', rung: 1 },
  { key: 'extra_ab12', label: 'Custom clubs', builtin: false, kind: 'clubs', rung: 2 },
  { key: 'clubs_1', label: '1 club', builtin: true, kind: 'clubs', rung: 1 },
  { key: 'found_league', label: 'Found a professional league', builtin: true, kind: 'found_league', rung: 4 },
]

describe('SIM-411 BQ growth UI', () => {
  it('splits builtin vs commissioner-added ladder rows', () => {
    assert.deepEqual(commissionerLadderRows(SAMPLE), [
      { key: 'extra_ab12', label: 'Custom clubs', builtin: false, kind: 'clubs', rung: 2 },
    ])
    assert.deepEqual(
      builtinLadderRows(SAMPLE).map((row) => row.key),
      ['elo_1600', 'clubs_1', 'found_league'],
    )
    assert.deepEqual(commissionerLadderRows(null), [])
    assert.deepEqual(builtinLadderRows(undefined), [])
  })

  it('groups builtin milestones by kind', () => {
    const groups = groupBuiltinLadderRows(SAMPLE)
    assert.deepEqual(
      groups.map((group) => [group.id, group.rows.map((row) => row.key)]),
      [
        ['clubs', ['clubs_1']],
        ['elo', ['elo_1600']],
        ['league', ['found_league']],
      ],
    )
  })

  it('treats max climb 0 as frozen and patches freeze / unfreeze knobs', () => {
    assert.equal(isBqGrowthFrozen({ max_climb: 0, neighbor_leak: 0.25 }), true)
    assert.equal(isBqGrowthFrozen({ max_climb: 1, neighbor_leak: 0 }), false)
    assert.deepEqual(freezeBqGrowthPatch(), { max_climb: 0, neighbor_leak: 0 })
    assert.deepEqual(unfreezeBqGrowthPatch(), { max_climb: 1, neighbor_leak: 0.25 })
  })

  it('treats built-in opt-in as off unless explicitly true', () => {
    assert.equal(isBqUseBuiltins(true), true)
    assert.equal(isBqUseBuiltins(false), false)
    assert.equal(isBqUseBuiltins(undefined), false)
    assert.equal(isBqUseBuiltins(null), false)
  })

  it('BqSpreadSetting exposes Freeze + custom milestones only, no built-in opt-in', () => {
    const source = readFileSync(join(here, '../components/BqSpreadSetting.jsx'), 'utf8')
    assert.equal(hasBqGrowthPresetControl(source), false)
    assert.equal(/growth\.presets/.test(source), false)
    assert.equal(/bq_growth_preset/.test(source), false)
    assert.match(source, /Freeze baseball quality|Freeze BQ/i)
    assert.doesNotMatch(source, /Use built-in milestones/i)
    assert.doesNotMatch(source, /use_builtins/)
    assert.doesNotMatch(source, /Built-in milestones/)
    assert.doesNotMatch(source, /groupBuiltinLadderRows|builtinLadderRows/)
    assert.match(source, /On-field rule pack does not control BQ/i)
    assert.match(source, /commissionerLadderRows/)
    assert.match(source, /showDeepPlaceHint/)
    assert.match(source, /Place above 4 needs a completed final-stage winners bracket/i)
    assert.match(source, /Reach last X/i)
  })
})
