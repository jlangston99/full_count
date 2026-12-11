/*
 * FILE GUIDE — stageGraph.test.js
 * What this is: Unit tests for the stage graph ↔ list-form payload (SIM-32, SIM-290).
 * What the user sees: N/A — CLI tests for the visual stage builder model.
 * API endpoints: Asserts stagesToPayload identity via graph document path.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { defaultConfigFields } from './stageConfigForm.js'
import { stagesFromApi, stagesToPayload } from './tournamentAuthoring.js'
import {
  addAdvancementEdge,
  appendStage,
  createAuthoringGroup,
  createAuthoringStage,
  deriveStageGraph,
  graphDocumentToStages,
  layoutStageGraph,
  mergeSnapLayout,
  removeStageAt,
  reorderStages,
  STAGE_GRAPH_SNAP,
  STAGE_REORDER_LOCK_REASON,
  stageReorderLockReason,
  stagesForPreset,
  stagesToGraphDocument,
  updateAdvancementEdge,
  validateStageGraph,
} from './stageGraph.js'

function cupStages() {
  const group = createAuthoringStage(0)
  group.name = 'Group Stage'
  group.format = 'pool_play'
  group.config_fields = defaultConfigFields('pool_play')
  group.groups = [createAuthoringGroup('Group A'), createAuthoringGroup('Group B')]
  group.advancement_rules = [
    {
      id: 'adv-1',
      from_group: 'ALL GROUPS',
      qualifier_type: 'top_n',
      spots: '2',
      to_stage: '2',
      to_group: '',
    },
  ]

  const knockout = createAuthoringStage(1)
  knockout.name = 'Knockout'
  knockout.format = 'single_elim'
  knockout.config_fields = {
    ...defaultConfigFields('single_elim'),
    team_count: '8',
    default_games: '1',
  }
  knockout.groups = []
  knockout.advancement_rules = []

  return [group, knockout]
}

describe('SIM-32 stage graph model', () => {
  it('derives stage nodes and advancement edges for a multi-stage cup', () => {
    const stages = cupStages()
    const graph = deriveStageGraph(stages)

    assert.equal(graph.nodes.length, 2)
    assert.equal(graph.nodes[0].format, 'pool_play')
    assert.equal(graph.nodes[0].groupCount, 2)
    assert.equal(graph.nodes[1].format, 'single_elim')
    assert.equal(graph.edges.length, 1)
    assert.equal(graph.edges[0].fromStageIndex, 0)
    assert.equal(graph.edges[0].toStageIndex, 1)
    assert.match(graph.edges[0].label, /top_n/)
  })

  it('layouts every node top-to-bottom in a single column', () => {
    const graph = deriveStageGraph(cupStages())
    const layout = layoutStageGraph(graph)
    for (const node of graph.nodes) {
      assert.ok(layout[node.id])
      assert.ok(layout[node.id].x >= 0)
      assert.ok(layout[node.id].y >= 0)
      assert.ok(layout[node.id].width > 0)
    }
    const first = layout[graph.nodes[0].id]
    const second = layout[graph.nodes[1].id]
    assert.equal(first.x, second.x)
    assert.ok(second.y > first.y + first.height)
  })

  it('appends new nodes below the lowest placed node', () => {
    const stages = cupStages()
    const graph = deriveStageGraph(stages)
    const layout = layoutStageGraph(graph)
    const next = appendStage(stages)
    const nextGraph = deriveStageGraph(next)
    const merged = mergeSnapLayout(layout, nextGraph)
    const priorIds = new Set(graph.nodes.map((node) => node.id))
    const added = nextGraph.nodes.find((node) => !priorIds.has(node.id))
    assert.ok(added)
    const maxBottom = Math.max(...graph.nodes.map((node) => layout[node.id].y + layout[node.id].height))
    assert.equal(merged[added.id].x, layout[graph.nodes[0].id].x)
    assert.ok(merged[added.id].y >= maxBottom)
  })

  it('round-trips stages through the graph document without changing API payload', () => {
    const stages = cupStages()
    const before = stagesToPayload(stages)
    const document = stagesToGraphDocument(stages)
    const restored = graphDocumentToStages(document)
    const after = stagesToPayload(restored)

    assert.equal(document.nodes.length, 2)
    assert.equal(document.edges.length, 1)
    assert.deepEqual(after, before)
  })

  it('round-trips API-hydrated stages the same as the list form path', () => {
    const apiStages = [
      {
        id: 10,
        stage_number: 1,
        name: 'Pools',
        format: 'pool_play',
        status: 'pending',
        current_bracket_round: null,
        config: { games_per_pair: 1, groups: ['Group A', 'Group B'] },
        groups: [
          { id: 1, name: 'Group A' },
          { id: 2, name: 'Group B' },
        ],
        advancement_rules: [
          {
            id: 5,
            from_group: null,
            qualifier_type: 'top_n',
            spots: 2,
            to_stage: 2,
            to_group: null,
          },
        ],
      },
      {
        id: 11,
        stage_number: 2,
        name: 'Finals',
        format: 'single_elim',
        status: 'pending',
        current_bracket_round: null,
        config: { team_count: 8, seeded: true, default_games: 1 },
        groups: [],
        advancement_rules: [],
      },
    ]

    const formStages = stagesFromApi(apiStages)
    const formPayload = stagesToPayload(formStages)
    const viaGraph = stagesToPayload(graphDocumentToStages(stagesToGraphDocument(formStages)))

    assert.deepEqual(viaGraph, formPayload)
    assert.equal(deriveStageGraph(formStages).edges.length, 1)
  })

  it('defaults bracket advancement edges to winner', () => {
    let stages = [createAuthoringStage(0)]
    stages[0].format = 'single_elim'
    stages[0].config_fields = { ...defaultConfigFields('single_elim'), independent_bracket_count: '4' }
    stages = appendStage(stages)
    stages = addAdvancementEdge(stages, 0, 1)
    const rule = stages[0].advancement_rules[0]
    assert.equal(rule.qualifier_type, 'winner')
    assert.equal(rule.spots, '4')
  })

  it('adds advancement edges and appends stages using the same form shape', () => {
    let stages = [createAuthoringStage(0)]
    stages = appendStage(stages)
    assert.equal(stages.length, 2)
    stages = addAdvancementEdge(stages, 0, 1, { qualifier_type: 'winner', spots: '1', from_group: '' })
    const graph = deriveStageGraph(stages)
    assert.equal(graph.edges.length, 1)
    assert.equal(graph.edges[0].qualifier_type, 'winner')
    assert.equal(stagesToPayload(stages)[0].advancement_rules[0].to_stage, 2)
  })

  it('rewrites destination stage numbers when a middle stage is removed', () => {
    let stages = cupStages()
    stages = appendStage(stages)
    stages = addAdvancementEdge(stages, 1, 2, { qualifier_type: 'winner', spots: '1' })
    assert.equal(optionalToStage(stages[1]), 3)
    stages = removeStageAt(stages, 0)
    assert.equal(stages.length, 2)
    assert.equal(optionalToStage(stages[0]), 2)
  })

  it('labels race_qualified and the other advancement kinds', () => {
    let stages = [createAuthoringStage(0)]
    stages[0].format = 'swiss_pool_race'
    stages[0].config_fields = defaultConfigFields('swiss_pool_race')
    stages[0].groups = [createAuthoringGroup('Race')]
    stages = appendStage(stages)
    stages = addAdvancementEdge(stages, 0, 1)
    const edge = deriveStageGraph(stages).edges[0]
    assert.equal(edge.qualifier_type, 'race_qualified')
    assert.match(edge.label, /race_qualified/)
    assert.match(edge.label, /Race qualified/)

    stages = updateEdgeType(stages, 0, 0, 'top_n')
    assert.match(deriveStageGraph(stages).edges[0].label, /top_n/)
  })

  it('keeps snapped positions when a stage field changes', () => {
    const stages = cupStages()
    const graph = deriveStageGraph(stages)
    const layout = layoutStageGraph(graph)
    for (const node of graph.nodes) {
      assert.equal(layout[node.id].x % STAGE_GRAPH_SNAP, 0)
      assert.equal(layout[node.id].y % STAGE_GRAPH_SNAP, 0)
    }
    const renamed = stages.map((stage, index) => (index === 0 ? { ...stage, name: 'Group Stage typing…' } : stage))
    const nextGraph = deriveStageGraph(renamed)
    const kept = mergeSnapLayout(layout, nextGraph)
    assert.deepEqual(kept[graph.nodes[0].id], layout[graph.nodes[0].id])
    assert.deepEqual(kept[graph.nodes[1].id], layout[graph.nodes[1].id])
  })

  it('flags orphans, missing to_stage, and race versus pool mix', () => {
    const orphan = [createAuthoringStage(0), createAuthoringStage(1)]
    orphan[1].groups = []
    const orphanIssues = validateStageGraph(orphan)
    assert.ok(orphanIssues.some((issue) => issue.code === 'orphan' && issue.stageIndex === 1))

    const missing = cupStages()
    missing[0].advancement_rules = [
      {
        id: 'adv-blank',
        from_group: 'ALL GROUPS',
        qualifier_type: 'top_n',
        spots: '2',
        to_stage: '',
        to_group: '',
      },
    ]
    assert.ok(validateStageGraph(missing).some((issue) => issue.code === 'missing_to_stage'))

    const mixed = cupStages()
    mixed[0].advancement_rules[0].qualifier_type = 'race_qualified'
    assert.ok(validateStageGraph(mixed).some((issue) => issue.code === 'race_pool_mix'))

    const race = stagesForPreset('race_bracket')
    race[0].advancement_rules[0].qualifier_type = 'top_n'
    assert.ok(validateStageGraph(race).some((issue) => issue.code === 'race_pool_mix' && issue.ruleIndex === 0))
  })

  it('accepts a race edge into a bracket and a connected pool cup', () => {
    assert.deepEqual(validateStageGraph(stagesForPreset('race_bracket')), [])
    assert.deepEqual(validateStageGraph(stagesForPreset('pool_knockout')), [])
    assert.deepEqual(validateStageGraph(stagesForPreset('triple_elim')), [])
    assert.deepEqual(validateStageGraph(stagesForPreset('independent_brackets')), [])
  })
})

describe('SIM-290 graph save matches the list form', () => {
  const formats = [
    'pool_play',
    'swiss',
    'swiss_pool_race',
    'single_elim',
    'double_elim',
    'triple_elim',
    'best_of_series',
  ]

  for (const format of formats) {
    it(`round-trips ${format} through the graph without changing the save payload`, () => {
      const stages = stagesForFormat(format)
      assert.deepEqual(payloadViaGraph(stages), stagesToPayload(stages))
    })
  }

  it('round-trips triple elimination and independent brackets with advancement', () => {
    const triple = stageForFormat('triple_elim', 0, {
      name: 'Triple Elim',
      config_fields: {
        independent_bracket_count: '2',
        teams_per_bracket: '4',
        team_count: '8',
        default_games: '1',
      },
    })
    const finals = stageForFormat('single_elim', 1, { name: 'Final' })
    triple.advancement_rules = [
      {
        id: 'te-win',
        from_group: '',
        qualifier_type: 'winner',
        spots: '2',
        to_stage: '2',
        to_group: '',
      },
    ]
    const stages = [triple, finals]
    const direct = stagesToPayload(stages)
    assert.equal(direct[0].format, 'triple_elim')
    assert.equal(direct[0].config.independent_bracket_count, 2)
    assert.equal(direct[0].advancement_rules[0].qualifier_type, 'winner')
    assert.deepEqual(payloadViaGraph(stages), direct)

    const independent = stagesForPreset('independent_brackets')
    const independentPayload = stagesToPayload(independent)
    assert.equal(independentPayload[0].config.independent_bracket_count, 4)
    assert.equal(independentPayload[0].config.teams_per_bracket, 8)
    assert.deepEqual(payloadViaGraph(independent), independentPayload)
  })

  it('round-trips swiss_pool_race with race_qualified the same as the list form', () => {
    const stages = stagesForPreset('race_bracket')
    const direct = stagesToPayload(stages)
    assert.equal(direct[0].format, 'swiss_pool_race')
    assert.equal(direct[0].advancement_rules[0].qualifier_type, 'race_qualified')
    assert.deepEqual(payloadViaGraph(stages), direct)
    assert.match(deriveStageGraph(stages).edges[0].label, /race_qualified/)
  })
})

function optionalToStage(stage) {
  const rule = (stage.advancement_rules || []).find((row) => row.to_stage)
  return rule ? Number(rule.to_stage) : null
}

const GROUP_FORMATS = new Set(['pool_play', 'swiss', 'swiss_pool_race'])

function updateEdgeType(stages, stageIndex, ruleIndex, qualifierType) {
  return updateAdvancementEdge(stages, stageIndex, ruleIndex, 'qualifier_type', qualifierType)
}

function stageForFormat(format, index, overrides = {}) {
  const stage = createAuthoringStage(index)
  stage.name = overrides.name || `${format} ${index + 1}`
  stage.format = format
  stage.config_fields = {
    ...defaultConfigFields(format),
    ...(overrides.config_fields || {}),
  }
  stage.groups = overrides.groups || (GROUP_FORMATS.has(format) ? [createAuthoringGroup('Group A')] : [])
  stage.advancement_rules = []
  stage.config_extra = {}
  return stage
}

function stagesForFormat(format) {
  const stage = stageForFormat(format, 0)
  const next = stageForFormat('single_elim', 1, { name: 'Next' })
  const grouped = GROUP_FORMATS.has(format)
  const qualifier = format === 'swiss_pool_race'
    ? 'race_qualified'
    : format === 'best_of_series'
      ? 'series_winner'
      : grouped
        ? 'top_n'
        : 'winner'
  stage.advancement_rules = [
    {
      id: `${format}-adv`,
      from_group: grouped ? 'ALL GROUPS' : '',
      qualifier_type: qualifier,
      spots: qualifier === 'top_n' ? '2' : '1',
      to_stage: '2',
      to_group: '',
    },
  ]
  return [stage, next]
}

function payloadViaGraph(stages) {
  return stagesToPayload(graphDocumentToStages(stagesToGraphDocument(stages)))
}

function threeStageCup() {
  const pool = createAuthoringStage(0)
  pool.id = 101
  pool.name = 'Pool'
  pool.stage_number = 1
  pool.format = 'pool_play'
  pool.groups = [createAuthoringGroup('Group A')]
  pool.advancement_rules = [
    {
      id: 'pool-adv',
      from_group: 'ALL GROUPS',
      qualifier_type: 'top_n',
      spots: '2',
      to_stage: '2',
      to_group: '',
    },
  ]

  const knockout = createAuthoringStage(1)
  knockout.id = 102
  knockout.name = 'Knockout'
  knockout.stage_number = 2
  knockout.format = 'single_elim'
  knockout.groups = []
  knockout.advancement_rules = [
    {
      id: 'ko-adv',
      from_group: '',
      qualifier_type: 'winner',
      spots: '1',
      to_stage: '3',
      to_group: '',
    },
  ]

  const finalStage = createAuthoringStage(2)
  finalStage.id = 103
  finalStage.name = 'Final'
  finalStage.stage_number = 3
  finalStage.format = 'single_elim'
  finalStage.groups = []
  finalStage.advancement_rules = []

  return [pool, knockout, finalStage]
}

function cupPointers() {
  return {
    qualifierSpots: [
      { id: 9, qualifier_type: 'tournament_winner', spots: '1', source_stage_number: '3' },
    ],
    berthRecipes: [{ id: 4, kind: 'champion', source_stage_number: '2' }],
    hostSites: [
      { nation_id: '4', stage_scope: 'stage', stage_number: '1' },
      { nation_id: '5', stage_scope: 'all', stage_number: '' },
    ],
  }
}

describe('SIM-322 reorder stages', () => {
  it('moves knockout up and remaps pointers onto the same logical stages', () => {
    const stages = threeStageCup()
    const next = reorderStages(stages, 1, 0, cupPointers())

    assert.deepEqual(next.stages.map((stage) => stage.name), ['Knockout', 'Pool', 'Final'])
    assert.deepEqual(next.stages.map((stage) => stage.id), [102, 101, 103])
    assert.deepEqual(next.stages.map((stage) => stage.stage_number), [1, 2, 3])
    assert.equal(next.stages[1].advancement_rules[0].to_stage, '1')
    assert.equal(next.stages[0].advancement_rules[0].to_stage, '3')
    assert.equal(next.stages[1].groups[0].name, 'Group A')
    assert.equal(next.qualifierSpots[0].source_stage_number, '3')
    assert.equal(next.berthRecipes[0].source_stage_number, '1')
    assert.equal(next.hostSites[0].stage_number, '2')
    assert.equal(next.hostSites[1].stage_scope, 'all')
    assert.equal(next.hostSites[1].stage_number, '')

    const payload = stagesToPayload(next.stages)
    assert.equal(payload[0].id, 102)
    assert.equal(payload[1].id, 101)
    assert.deepEqual(payload[1].groups, [{ name: 'Group A' }])
    assert.equal(payload[1].advancement_rules[0].to_stage, 1)

    const edges = deriveStageGraph(next.stages).edges
    assert.equal(edges.find((edge) => edge.fromStageIndex === 1).toStageIndex, 0)
    assert.equal(edges.find((edge) => edge.fromStageIndex === 0).toStageIndex, 2)
  })

  it('moves knockout down and remaps pointers onto the same logical stages', () => {
    const next = reorderStages(threeStageCup(), 1, 2, cupPointers())

    assert.deepEqual(next.stages.map((stage) => stage.name), ['Pool', 'Final', 'Knockout'])
    assert.deepEqual(next.stages.map((stage) => stage.id), [101, 103, 102])
    assert.deepEqual(next.stages.map((stage) => stage.stage_number), [1, 2, 3])
    assert.equal(next.stages[0].advancement_rules[0].to_stage, '3')
    assert.equal(next.stages[2].advancement_rules[0].to_stage, '2')
    assert.equal(next.qualifierSpots[0].source_stage_number, '2')
    assert.equal(next.berthRecipes[0].source_stage_number, '3')
    assert.equal(next.hostSites[0].stage_number, '1')
    assert.equal(next.hostSites[0].stage_scope, 'stage')

    const payload = stagesToPayload(next.stages)
    assert.equal(payload[2].id, 102)
    assert.equal(payload[0].id, 101)
    assert.equal(payload[0].advancement_rules[0].to_stage, 3)
    assert.equal(payload[2].advancement_rules[0].to_stage, 2)
  })

  it('keeps canvas positions keyed by stage id when sequence changes', () => {
    const stages = threeStageCup()
    const before = layoutStageGraph(deriveStageGraph(stages))
    const next = reorderStages(stages, 0, 2).stages
    const kept = mergeSnapLayout(before, deriveStageGraph(next))
    assert.equal(next[2].id, 101)
    assert.equal(next[2].stage_number, 3)
    assert.deepEqual(kept['stage:101'], before['stage:101'])
    assert.deepEqual(kept['stage:102'], before['stage:102'])
    assert.deepEqual(kept['stage:103'], before['stage:103'])
  })

  it('omits client-only stage ids from the save payload', () => {
    const fresh = createAuthoringStage(0)
    assert.equal('id' in stagesToPayload([fresh])[0], false)
  })

  it('locks reorder only when the tournament already has games', () => {
    assert.equal(stageReorderLockReason(threeStageCup()), null)
    const played = threeStageCup()
    played[1] = { ...played[1], game_count: 2 }
    assert.equal(stageReorderLockReason(played), STAGE_REORDER_LOCK_REASON)
    assert.equal(stageReorderLockReason([{ game_count: 0 }, { bracket_game_count: 1 }]), STAGE_REORDER_LOCK_REASON)
  })
})
