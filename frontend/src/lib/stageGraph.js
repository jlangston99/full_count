/*
 * FILE GUIDE — stageGraph.js
 * What this is: Stage-graph model for the visual tournament stage builder (SIM-32, SIM-290, SIM-322).
 * What the user sees: Canvas nodes (stages/groups) and edges (advancement) mapped
 *   to the same form stage state Create/Edit already save.
 * API endpoints: None; graph ↔ stages; stages still go through stagesToPayload.
 */
import { defaultConfigFields } from './stageConfigForm.js'
import {
  ALL_GROUPS_VALUE,
  hasStartedAdvancementRule,
  optionalInteger,
  cleanText,
} from './tournamentAuthoring.js'

let graphIdSeq = 0

/**
 * Stable client id for new stages/groups/rules in the builder.
 */
export function nextStageGraphId(prefix = 'sg') {
  graphIdSeq += 1
  return `${prefix}-${Date.now()}-${graphIdSeq}`
}

/**
 * Blank group row matching Create/Edit form shape.
 */
export function createAuthoringGroup(name = '') {
  return {
    id: nextStageGraphId('group'),
    name,
  }
}

/**
 * Blank advancement rule row matching Create/Edit form shape.
 */
export function createAuthoringAdvancementRule(overrides = {}) {
  return {
    id: nextStageGraphId('advancement'),
    from_group: '',
    qualifier_type: '',
    spots: '1',
    to_stage: '',
    to_group: '',
    ...overrides,
  }
}

/**
 * Blank stage row matching Create/Edit form shape.
 */
export function createAuthoringStage(index = 0) {
  const stageNumber = index + 1
  const format = stageNumber === 1 ? 'pool_play' : 'single_elim'
  return {
    id: nextStageGraphId('stage'),
    name: stageNumber === 1 ? 'Group Stage' : `Stage ${stageNumber}`,
    format,
    status: 'pending',
    current_bracket_round: '',
    config_fields: defaultConfigFields(format),
    config_extra: {},
    groups: stageNumber === 1 ? [createAuthoringGroup('Group A')] : [],
    advancement_rules: [],
  }
}

/**
 * Canonical node id for a stage in the graph.
 */
export function stageNodeId(stage, index) {
  if (stage?.id != null && stage.id !== '') {
    return `stage:${stage.id}`
  }
  return `stage-idx:${index}`
}

const QUALIFIER_LABELS = {
  top_n: (spots) => (spots != null ? `Top ${spots}` : 'Top N'),
  rank_n: (spots) => (spots != null ? `Rank ${spots}` : 'Rank N'),
  winner: (spots) => (spots != null && spots !== 1 ? `Winner · ${spots}` : 'Winner'),
  series_winner: (spots) => (spots != null && spots !== 1 ? `Series winner · ${spots}` : 'Series winner'),
  round_winners: (spots) => (spots != null ? `Round ${spots} winners` : 'Round winners'),
  race_qualified: () => 'Race qualified',
}

/**
 * Stable id for an advancement edge. Matches the rule row the list form edits.
 */
export function advancementEdgeId(rule, stageIndex, ruleIndex) {
  if (rule?.id != null && rule.id !== '') {
    return `edge:${rule.id}`
  }
  return `edge:${stageIndex}:${ruleIndex}`
}

/**
 * Human label for an advancement edge. Always includes the payload qualifier kind.
 */
export function edgeLabel(rule = {}) {
  const type = cleanText(rule.qualifier_type) || 'advance'
  const spots = optionalInteger(rule.spots)
  const from = cleanText(rule.from_group)
  const friendly = QUALIFIER_LABELS[type]?.(spots)
  const parts = friendly ? [friendly, type] : [type]
  if (!friendly && spots != null) {
    parts.push(`${spots}`)
  }
  if (from && from.toUpperCase() !== ALL_GROUPS_VALUE) {
    parts.push(`from ${from}`)
  } else if (from) {
    parts.push('all groups')
  }
  return parts.join(' · ')
}

/**
 * Derive canvas nodes + edges from tournament stage form state.
 * Stages remain the source of truth; this is a view model only.
 */
export function deriveStageGraph(stages = []) {
  const nodes = stages.map((stage, index) => {
    const stageNumber = optionalInteger(stage.stage_number) ?? index + 1
    const groupNames = (stage.groups || [])
      .map((group) => cleanText(group.name))
      .filter(Boolean)
    return {
      id: stageNodeId(stage, index),
      kind: 'stage',
      stageIndex: index,
      stageNumber,
      name: cleanText(stage.name) || `Stage ${stageNumber}`,
      format: cleanText(stage.format) || 'pool_play',
      status: cleanText(stage.status) || 'pending',
      groupNames,
      groupCount: groupNames.length,
      ruleCount: (stage.advancement_rules || []).filter(hasStartedAdvancementRule).length,
    }
  })

  const edges = []
  stages.forEach((stage, fromIndex) => {
    ;(stage.advancement_rules || []).forEach((rule, ruleIndex) => {
      const toStageNumber = optionalInteger(rule.to_stage)
      if (!toStageNumber) {
        return
      }
      const toIndex = toStageNumber - 1
      if (toIndex < 0 || toIndex >= stages.length) {
        return
      }
      edges.push({
        id: advancementEdgeId(rule, fromIndex, ruleIndex),
        fromNodeId: stageNodeId(stage, fromIndex),
        toNodeId: stageNodeId(stages[toIndex], toIndex),
        fromStageIndex: fromIndex,
        toStageIndex: toIndex,
        ruleIndex,
        qualifier_type: rule.qualifier_type || '',
        spots: rule.spots != null ? String(rule.spots) : '',
        from_group: rule.from_group || '',
        to_group: rule.to_group || '',
        label: edgeLabel(rule),
      })
    })
  })

  return { nodes, edges }
}

/** Grid size for canvas positions. Field edits must not move nodes off this grid. */
export const STAGE_GRAPH_SNAP = 8

/**
 * Snap a layout box onto the stage-graph grid.
 */
export function snapLayoutBox(box, grid = STAGE_GRAPH_SNAP) {
  if (!box) {
    return box
  }
  return {
    ...box,
    x: Math.round(box.x / grid) * grid,
    y: Math.round(box.y / grid) * grid,
  }
}

/**
 * Top-to-bottom snapped layout. One column so large tournaments stay within viewport width.
 */
export function layoutStageGraph(
  graph,
  {
    nodeWidth = 224,
    nodeHeight = 112,
    gapY = 96,
    originX = 32,
    originY = 40,
  } = {},
) {
  const positions = {}
  ;(graph?.nodes || []).forEach((node, index) => {
    positions[node.id] = snapLayoutBox({
      x: originX,
      y: originY + index * (nodeHeight + gapY),
      width: nodeWidth,
      height: nodeHeight,
    })
  })
  return positions
}

/**
 * Keep existing node positions. Only new nodes get a snapped slot.
 * Typing in the inspector must not recompute the column.
 */
export function mergeSnapLayout(previousPositions, graph, options = {}) {
  const auto = layoutStageGraph(graph, options)
  const gapY = options.gapY ?? 96
  const next = {}
  for (const node of graph?.nodes || []) {
    const prior = previousPositions?.[node.id]
    if (prior) {
      next[node.id] = {
        x: prior.x,
        y: prior.y,
        width: auto[node.id].width,
        height: auto[node.id].height,
      }
      continue
    }
    const placed = Object.values(next)
    if (!placed.length) {
      next[node.id] = auto[node.id]
      continue
    }
    const maxBottom = placed.reduce((max, box) => Math.max(max, box.y + box.height), 0)
    next[node.id] = snapLayoutBox({
      ...auto[node.id],
      x: auto[node.id].x,
      y: maxBottom + gapY,
    })
  }
  return next
}

/**
 * Document that round-trips stages through the graph view without schema drift.
 * Save path remains stagesToPayload(doc.stages) — identical to the list form.
 */
export function stagesToGraphDocument(stages = []) {
  const cloned = stages.map((stage) => ({
    ...stage,
    config_fields: stage.config_fields ? { ...stage.config_fields } : defaultConfigFields(stage.format || 'pool_play'),
    config_extra: { ...(stage.config_extra || {}) },
    groups: (stage.groups || []).map((group) => ({ ...group })),
    advancement_rules: (stage.advancement_rules || []).map((rule) => ({ ...rule })),
  }))
  const graph = deriveStageGraph(cloned)
  return {
    version: 1,
    stages: cloned,
    nodes: graph.nodes,
    edges: graph.edges,
    layout: layoutStageGraph(graph),
  }
}

/**
 * Recover stages from a graph document (same form shape Create/Edit edit).
 */
export function graphDocumentToStages(document) {
  if (!document || !Array.isArray(document.stages)) {
    return []
  }
  return document.stages.map((stage) => ({
    ...stage,
    config_fields: stage.config_fields ? { ...stage.config_fields } : defaultConfigFields(stage.format || 'pool_play'),
    config_extra: { ...(stage.config_extra || {}) },
    groups: (stage.groups || []).map((group) => ({ ...group })),
    advancement_rules: (stage.advancement_rules || []).map((rule) => ({ ...rule })),
  }))
}

/**
 * Append a stage; returns next stages array.
 */
export function appendStage(stages = []) {
  return [...stages, createAuthoringStage(stages.length)]
}

/**
 * Remove a stage and rewrite to_stage references that pointed past it.
 */
export function removeStageAt(stages = [], stageIndex) {
  if (stages.length <= 1 || stageIndex < 0 || stageIndex >= stages.length) {
    return stages
  }
  const next = stages
    .filter((_, index) => index !== stageIndex)
    .map((stage) => ({
      ...stage,
      advancement_rules: (stage.advancement_rules || [])
        .map((rule) => {
          const toStage = optionalInteger(rule.to_stage)
          if (toStage == null) {
            return rule
          }
          if (toStage === stageIndex + 1) {
            return { ...rule, to_stage: '' }
          }
          if (toStage > stageIndex + 1) {
            return { ...rule, to_stage: String(toStage - 1) }
          }
          return rule
        })
        .filter(Boolean),
    }))
  return next
}

/** Shown when Up/Down must stay disabled because the tournament already has games. */
export const STAGE_REORDER_LOCK_REASON = 'Stage order is locked because this tournament already has games.'

/**
 * One-line lock reason when any stage already has games. Null while the event is unplayed.
 */
export function stageReorderLockReason(stages = []) {
  const locked = (stages || []).some((stage) => {
    const gameCount = Number(stage?.game_count)
    if (Number.isFinite(gameCount) && gameCount > 0) {
      return true
    }
    const bracketCount = Number(stage?.bracket_game_count)
    if (Number.isFinite(bracketCount) && bracketCount > 0) {
      return true
    }
    return Array.isArray(stage?.games) && stage.games.length > 0
  })
  return locked ? STAGE_REORDER_LOCK_REASON : null
}

/**
 * Old 1-based stage number → new 1-based number after moving fromIndex to toIndex.
 */
export function stageNumberRemap(length, fromIndex, toIndex) {
  const order = Array.from({ length }, (_, index) => index)
  if (
    length <= 0 ||
    fromIndex === toIndex ||
    fromIndex < 0 ||
    toIndex < 0 ||
    fromIndex >= length ||
    toIndex >= length
  ) {
    return new Map(order.map((index) => [index + 1, index + 1]))
  }
  const [moved] = order.splice(fromIndex, 1)
  order.splice(toIndex, 0, moved)
  const map = new Map()
  order.forEach((oldIndex, newIndex) => {
    map.set(oldIndex + 1, newIndex + 1)
  })
  return map
}

/**
 * Keep the written type (string form fields vs numeric payloads) when a pointer moves.
 */
function rewriteStagePointer(value, numberMap) {
  const current = optionalInteger(value)
  if (current == null || !numberMap.has(current)) {
    return value
  }
  const next = numberMap.get(current)
  if (next === current) {
    return value
  }
  return typeof value === 'number' ? next : String(next)
}

/**
 * Move one stage and remap every stage-number pointer.
 * Sequence is 1..n afterward. Canvas XY is not touched — nodes stay keyed by stage id.
 *
 * Pointers: advancement to_stage, qualifier source_stage_number, berth recipe
 * source_stage_number, and host sites whose stage_scope is a single stage.
 */
export function reorderStages(stages = [], fromIndex, toIndex, extras = {}) {
  const list = Array.isArray(stages) ? stages : []
  const qualifierSpots = Array.isArray(extras.qualifierSpots) ? extras.qualifierSpots : []
  const berthRecipes = Array.isArray(extras.berthRecipes) ? extras.berthRecipes : []
  const hostSites = Array.isArray(extras.hostSites) ? extras.hostSites : []
  if (
    fromIndex === toIndex ||
    fromIndex < 0 ||
    toIndex < 0 ||
    fromIndex >= list.length ||
    toIndex >= list.length
  ) {
    return {
      stages: list,
      qualifierSpots,
      berthRecipes,
      hostSites,
    }
  }

  const numberMap = stageNumberRemap(list.length, fromIndex, toIndex)
  const moved = list.map((stage) => ({ ...stage }))
  const [item] = moved.splice(fromIndex, 1)
  moved.splice(toIndex, 0, item)
  const nextStages = moved.map((stage, index) => ({
    ...stage,
    stage_number: index + 1,
    advancement_rules: (stage.advancement_rules || []).map((rule) => ({
      ...rule,
      to_stage: rewriteStagePointer(rule.to_stage, numberMap),
    })),
  }))

  return {
    stages: nextStages,
    qualifierSpots: qualifierSpots.map((spot) => ({
      ...spot,
      source_stage_number: rewriteStagePointer(spot.source_stage_number, numberMap),
    })),
    berthRecipes: berthRecipes.map((recipe) => ({
      ...recipe,
      source_stage_number: rewriteStagePointer(recipe.source_stage_number, numberMap),
    })),
    hostSites: hostSites.map((site) => {
      if (String(site?.stage_scope || '').toLowerCase() !== 'stage') {
        return site
      }
      return {
        ...site,
        stage_number: rewriteStagePointer(site.stage_number, numberMap),
      }
    }),
  }
}

const BRACKET_FORMATS = new Set(['single_elim', 'double_elim', 'triple_elim'])

/**
 * Default spots for a bracket → later-stage advancement edge.
 */
function defaultBracketAdvancementSpots(fromStage) {
  const independentCount = optionalInteger(fromStage?.config_fields?.independent_bracket_count)
  if (independentCount != null && independentCount > 1) {
    return String(independentCount)
  }
  return '1'
}

/**
 * Add an advancement edge from one stage to another (1-based destination).
 */
export function addAdvancementEdge(stages = [], fromStageIndex, toStageIndex, overrides = {}) {
  if (fromStageIndex < 0 || fromStageIndex >= stages.length) {
    return stages
  }
  if (toStageIndex < 0 || toStageIndex >= stages.length || toStageIndex === fromStageIndex) {
    return stages
  }
  const fromStage = stages[fromStageIndex]
  const format = cleanText(fromStage?.format)
  const defaults = format === 'swiss_pool_race'
    ? {
        qualifier_type: 'race_qualified',
        spots: '1',
        from_group: ALL_GROUPS_VALUE,
      }
    : BRACKET_FORMATS.has(format)
      ? {
          qualifier_type: 'winner',
          spots: defaultBracketAdvancementSpots(fromStage),
          from_group: '',
        }
      : format === 'best_of_series'
        ? {
            qualifier_type: 'series_winner',
            spots: '1',
            from_group: '',
          }
        : {
            qualifier_type: 'top_n',
            spots: '2',
            from_group: ALL_GROUPS_VALUE,
          }
  const rule = createAuthoringAdvancementRule({
    ...defaults,
    to_stage: String(toStageIndex + 1),
    to_group: '',
    ...overrides,
  })
  return stages.map((stage, index) =>
    index === fromStageIndex
      ? { ...stage, advancement_rules: [...(stage.advancement_rules || []), rule] }
      : stage,
  )
}

/**
 * Update one advancement rule on a stage.
 */
export function updateAdvancementEdge(stages = [], fromStageIndex, ruleIndex, field, value) {
  return stages.map((stage, index) => {
    if (index !== fromStageIndex) {
      return stage
    }
    return {
      ...stage,
      advancement_rules: (stage.advancement_rules || []).map((rule, rIndex) =>
        rIndex === ruleIndex ? { ...rule, [field]: value } : rule,
      ),
    }
  })
}

/**
 * Remove one advancement rule from a stage.
 */
export function removeAdvancementEdge(stages = [], fromStageIndex, ruleIndex) {
  return stages.map((stage, index) => {
    if (index !== fromStageIndex) {
      return stage
    }
    return {
      ...stage,
      advancement_rules: (stage.advancement_rules || []).filter((_, rIndex) => rIndex !== ruleIndex),
    }
  })
}

const POOL_QUALIFIER_TYPES = new Set(['top_n', 'rank_n'])
const RACE_FORMAT = 'swiss_pool_race'
const RACE_QUALIFIER = 'race_qualified'

/**
 * 0-based destination for a rule that points at a different stage, or null.
 */
function destinationIndex(stages, fromIndex, rule) {
  const toStage = optionalInteger(rule?.to_stage)
  if (toStage == null || toStage < 1 || toStage > stages.length || toStage === fromIndex + 1) {
    return null
  }
  return toStage - 1
}

/**
 * Graph problems that should block save and render on a node or edge.
 * Codes: missing_to_stage, race_pool_mix, orphan.
 */
export function validateStageGraph(stages = []) {
  const issues = []
  stages.forEach((stage, stageIndex) => {
    const format = cleanText(stage.format) || ''
    ;(stage.advancement_rules || []).forEach((rule, ruleIndex) => {
      if (!hasStartedAdvancementRule(rule)) {
        return
      }
      const type = cleanText(rule.qualifier_type) || ''
      const toStage = optionalInteger(rule.to_stage)
      const toIndex = destinationIndex(stages, stageIndex, rule)
      if (toStage == null) {
        issues.push({
          stageIndex,
          ruleIndex,
          code: 'missing_to_stage',
          message: `Stage ${stageIndex + 1} has an advancement rule with a missing to_stage.`,
        })
      } else if (toIndex == null) {
        issues.push({
          stageIndex,
          ruleIndex,
          code: 'missing_to_stage',
          message: `Stage ${stageIndex + 1} advancement to_stage does not match another stage.`,
        })
      }
      if (type === RACE_QUALIFIER && format !== RACE_FORMAT) {
        issues.push({
          stageIndex,
          ruleIndex,
          code: 'race_pool_mix',
          message: `Stage ${stageIndex + 1} mixes race_qualified with ${format || 'this format'}. Use race_qualified only on Swiss Pool Race stages.`,
        })
      }
      if (format === RACE_FORMAT && POOL_QUALIFIER_TYPES.has(type)) {
        issues.push({
          stageIndex,
          ruleIndex,
          code: 'race_pool_mix',
          message: `Stage ${stageIndex + 1} mixes ${type} with Swiss Pool Race. Race stages advance with race_qualified, not pool qualifiers.`,
        })
      }
    })
  })

  if (stages.length > 1) {
    const reachable = new Set([0])
    const queue = [0]
    while (queue.length) {
      const index = queue.shift()
      ;(stages[index]?.advancement_rules || []).forEach((rule) => {
        if (!cleanText(rule.qualifier_type)) {
          return
        }
        const toIndex = destinationIndex(stages, index, rule)
        if (toIndex == null || reachable.has(toIndex)) {
          return
        }
        reachable.add(toIndex)
        queue.push(toIndex)
      })
    }
    for (let index = 1; index < stages.length; index += 1) {
      if (!reachable.has(index)) {
        issues.push({
          stageIndex: index,
          ruleIndex: null,
          code: 'orphan',
          message: `Stage ${index + 1} is an orphan: nothing advances into this stage.`,
        })
      }
    }
  }

  return issues
}

/**
 * First graph error, or null when the stage graph can be saved.
 */
export function stageGraphErrorMessage(stages) {
  return validateStageGraph(stages)[0]?.message || null
}

/**
 * Locate a canvas edge id back to the form rule it edits.
 */
export function findAdvancementRule(stages = [], edgeId) {
  for (let stageIndex = 0; stageIndex < stages.length; stageIndex += 1) {
    const rules = stages[stageIndex].advancement_rules || []
    for (let ruleIndex = 0; ruleIndex < rules.length; ruleIndex += 1) {
      if (advancementEdgeId(rules[ruleIndex], stageIndex, ruleIndex) === edgeId) {
        return { stageIndex, ruleIndex, rule: rules[ruleIndex] }
      }
    }
  }
  return null
}

export const STAGE_GRAPH_PRESETS = [
  { id: 'pool_knockout', label: 'Pool → knockout' },
  { id: 'race_bracket', label: 'Race → bracket' },
  { id: 'triple_elim', label: 'Triple elimination' },
  { id: 'independent_brackets', label: 'Independent brackets' },
]

/**
 * Optional start graphs. Same stage form shape as the list editor — not a second schema.
 */
export function stagesForPreset(presetId) {
  if (presetId === 'pool_knockout') {
    const pools = createAuthoringStage(0)
    pools.name = 'Group Stage'
    pools.format = 'pool_play'
    pools.config_fields = defaultConfigFields('pool_play')
    pools.groups = [createAuthoringGroup('Group A'), createAuthoringGroup('Group B')]
    pools.advancement_rules = [
      createAuthoringAdvancementRule({
        from_group: ALL_GROUPS_VALUE,
        qualifier_type: 'top_n',
        spots: '2',
        to_stage: '2',
      }),
    ]
    const knockout = createAuthoringStage(1)
    knockout.name = 'Knockout'
    knockout.format = 'single_elim'
    knockout.config_fields = defaultConfigFields('single_elim')
    knockout.groups = []
    return [pools, knockout]
  }

  if (presetId === 'race_bracket') {
    const race = createAuthoringStage(0)
    race.name = 'Pool Race'
    race.format = 'swiss_pool_race'
    race.config_fields = defaultConfigFields('swiss_pool_race')
    race.groups = [createAuthoringGroup('Race')]
    race.advancement_rules = [
      createAuthoringAdvancementRule({
        from_group: ALL_GROUPS_VALUE,
        qualifier_type: 'race_qualified',
        spots: '1',
        to_stage: '2',
      }),
    ]
    const bracket = createAuthoringStage(1)
    bracket.name = 'Bracket'
    bracket.format = 'single_elim'
    bracket.config_fields = defaultConfigFields('single_elim')
    bracket.groups = []
    return [race, bracket]
  }

  if (presetId === 'triple_elim') {
    const stage = createAuthoringStage(0)
    stage.name = 'Triple Elimination'
    stage.format = 'triple_elim'
    stage.config_fields = { ...defaultConfigFields('triple_elim'), team_count: '8', default_games: '1' }
    stage.groups = []
    stage.advancement_rules = []
    return [stage]
  }

  if (presetId === 'independent_brackets') {
    const stage = createAuthoringStage(0)
    stage.name = 'Independent Brackets'
    stage.format = 'single_elim'
    stage.config_fields = {
      ...defaultConfigFields('single_elim'),
      team_count: '32',
      default_games: '1',
      independent_bracket_count: '4',
      teams_per_bracket: '8',
    }
    stage.groups = []
    stage.advancement_rules = []
    return [stage]
  }

  return null
}
