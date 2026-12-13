/*
 * FILE GUIDE — StageGraphBuilder.jsx
 * What this is: Visual canvas stage builder (SIM-32 / SIM-290) for Create/Edit Tournament.
 * What the user sees: Vertical (top→bottom) snapped stage nodes, labeled advancement
 *   edges, undo, and a sticky format inspector that reuses StageConfigFields — same
 *   payload as the list form.
 * API endpoints: None; parent still posts via stagesToPayload / create payload.
 */
import { useEffect, useMemo, useRef, useState } from 'react'

import { ActionButton, Field, SelectInput, TextInput } from './AuthoringKit.jsx'
import StageConfigFields from './StageConfigFields.jsx'
import { EDIT_TOURNAMENT_TIPS as CREATE_TOURNAMENT_TIPS } from '../lib/tournamentFieldTips.js'
import { defaultConfigFields } from '../lib/stageConfigForm.js'
import {
  ALL_GROUPS_VALUE,
  advancementQualifierTypes,
  destinationStageGroupNameOptions,
  stageFormatOptions,
  stageGroupNameOptions,
  stageStatusOptions,
} from '../lib/tournamentAuthoring.js'
import {
  addAdvancementEdge,
  appendStage,
  createAuthoringAdvancementRule,
  createAuthoringGroup,
  deriveStageGraph,
  findAdvancementRule,
  mergeSnapLayout,
  removeAdvancementEdge,
  removeStageAt,
  reorderStages,
  snapLayoutBox,
  STAGE_GRAPH_PRESETS,
  stagesForPreset,
  updateAdvancementEdge,
  validateStageGraph,
} from '../lib/stageGraph.js'

const FORMAT_LABELS = Object.fromEntries(stageFormatOptions.map((option) => [option.value, option.label]))

/**
 * Join class names.
 */
function cx(...values) {
  return values.filter(Boolean).join(' ')
}

/**
 * Deep copy of form stages for one undo step.
 */
function cloneStages(stages) {
  return structuredClone(stages)
}

/**
 * Anchor point on a laid-out node (top or bottom center).
 */
function nodeAnchor(pos, side) {
  if (!pos) {
    return { x: 0, y: 0 }
  }
  return {
    x: pos.x + pos.width / 2,
    y: side === 'top' ? pos.y : pos.y + pos.height,
  }
}

/**
 * SVG path for an advancement edge between two stage cards (top→bottom flow).
 */
function edgePath(fromPos, toPos) {
  const start = nodeAnchor(fromPos, 'bottom')
  const end = nodeAnchor(toPos, 'top')
  const midY = (start.y + end.y) / 2
  return `M ${start.x} ${start.y} C ${start.x} ${midY}, ${end.x} ${midY}, ${end.x} ${end.y}`
}

/**
 * Issues that should render on the stage card (orphans and rules with no drawn edge).
 */
function issuesOnNode(issues, edges, stageIndex) {
  return issues.filter((issue) => {
    if (issue.stageIndex !== stageIndex) {
      return false
    }
    if (issue.ruleIndex == null) {
      return true
    }
    return !edges.some((edge) => edge.fromStageIndex === stageIndex && edge.ruleIndex === issue.ruleIndex)
  })
}

/**
 * Issue that should render on a drawn advancement edge.
 */
function issueOnEdge(issues, edge) {
  return (
    issues.find((issue) => issue.stageIndex === edge.fromStageIndex && issue.ruleIndex === edge.ruleIndex) || null
  )
}

/**
 * Up / Down for one stage. First has no Up; last has no Down. Disabled entirely when reorder is locked.
 */
export function StageReorderButtons({ index, count, disabled = false, onMove }) {
  const atStart = index <= 0
  const atEnd = index >= count - 1
  return (
    <div className="flex items-center gap-2">
      <ActionButton
        type="button"
        aria-label="Move stage up"
        disabled={disabled || atStart}
        onClick={() => onMove(index, index - 1)}
      >
        Up
      </ActionButton>
      <ActionButton
        type="button"
        aria-label="Move stage down"
        disabled={disabled || atEnd}
        onClick={() => onMove(index, index + 1)}
      >
        Down
      </ActionButton>
    </div>
  )
}

/**
 * Visual stage graph + inspector. Mutates the same stages array the list form uses.
 * Dragging a node changes canvas XY only. Play order changes through Up / Down.
 */
export default function StageGraphBuilder({
  stages,
  onStagesChange,
  qualifierSpots = [],
  berthRecipes = [],
  hostSites = [],
  onAuthoringChange,
  reorderDisabled = false,
  reorderReason = null,
}) {
  const [selectedStageId, setSelectedStageId] = useState(() => stages[0]?.id ?? null)
  const [selectedEdgeId, setSelectedEdgeId] = useState(null)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [positions, setPositions] = useState({})
  const [draftEdge, setDraftEdge] = useState(null)
  const [presetId, setPresetId] = useState('')
  const [history, setHistory] = useState([])
  const [connectToIndex, setConnectToIndex] = useState('')
  const dragRef = useRef(null)
  const nodeDragRef = useRef(null)
  const connectRef = useRef(null)
  const canvasRef = useRef(null)

  const graph = useMemo(() => deriveStageGraph(stages), [stages])
  const layout = useMemo(() => mergeSnapLayout(positions, graph), [positions, graph])
  const issues = useMemo(() => validateStageGraph(stages), [stages])

  const canvasSize = useMemo(() => {
    let maxX = 640
    let maxY = 360
    for (const node of graph.nodes) {
      const pos = layout[node.id]
      if (!pos) continue
      maxX = Math.max(maxX, pos.x + pos.width + 120)
      maxY = Math.max(maxY, pos.y + pos.height + 120)
    }
    return { width: maxX, height: maxY }
  }, [graph.nodes, layout])

  useEffect(() => {
    if (!stages.length) {
      setSelectedStageId(null)
      return
    }
    if (!stages.some((stage) => stage.id === selectedStageId)) {
      setSelectedStageId(stages[0].id)
    }
  }, [stages, selectedStageId])

  const selectedStageIndex = stages.findIndex((stage) => stage.id === selectedStageId)
  const resolvedStageIndex = selectedStageIndex >= 0 ? selectedStageIndex : 0
  const selectedStage = stages[resolvedStageIndex] || null
  const selectedEdge = graph.edges.find((edge) => edge.id === selectedEdgeId) || null
  const selectedRuleRef = findAdvancementRule(stages, selectedEdgeId)

  function commitStages(updater) {
    const snapshot = cloneStages(stages)
    const snapshotKey = JSON.stringify(snapshot)
    setHistory((current) => {
      const last = current[current.length - 1]
      const lastStages = last?.stages || last
      if (lastStages && JSON.stringify(lastStages) === snapshotKey) {
        return current
      }
      return [...current, { stages: snapshot }].slice(-40)
    })
    onStagesChange(updater)
  }

  function undo() {
    const previous = history[history.length - 1]
    if (!previous) {
      return
    }
    setHistory(history.slice(0, -1))
    if (previous.authoring && onAuthoringChange) {
      onAuthoringChange(previous.authoring)
      return
    }
    onStagesChange(previous.stages || previous)
  }

  function selectStage(index) {
    const stage = stages[index]
    if (!stage) {
      return
    }
    setSelectedStageId(stage.id)
    setSelectedEdgeId(null)
  }

  function updateStageField(field, value) {
    commitStages((current) =>
      current.map((stage, index) => {
        if (index !== resolvedStageIndex) {
          return stage
        }
        if (field === 'format') {
          return {
            ...stage,
            format: value,
            config_fields: defaultConfigFields(value),
            config_extra: {},
          }
        }
        return { ...stage, [field]: value }
      }),
    )
  }

  function updateConfigField(field, value) {
    commitStages((current) =>
      current.map((stage, index) =>
        index === resolvedStageIndex
          ? {
              ...stage,
              config_fields: {
                ...(stage.config_fields || defaultConfigFields(stage.format)),
                [field]: value,
              },
            }
          : stage,
      ),
    )
  }

  function addRoundBestOf() {
    commitStages((current) =>
      current.map((stage, index) => {
        if (index !== resolvedStageIndex) return stage
        const fields = stage.config_fields || defaultConfigFields(stage.format)
        return {
          ...stage,
          config_fields: {
            ...fields,
            round_best_of: [...(fields.round_best_of || []), { round: '', games: '' }],
          },
        }
      }),
    )
  }

  function updateRoundBestOf(rowIndex, field, value) {
    commitStages((current) =>
      current.map((stage, index) => {
        if (index !== resolvedStageIndex) return stage
        const fields = stage.config_fields || defaultConfigFields(stage.format)
        const roundBestOf = [...(fields.round_best_of || [])]
        roundBestOf[rowIndex] = { ...roundBestOf[rowIndex], [field]: value }
        return { ...stage, config_fields: { ...fields, round_best_of: roundBestOf } }
      }),
    )
  }

  function removeRoundBestOf(rowIndex) {
    commitStages((current) =>
      current.map((stage, index) => {
        if (index !== resolvedStageIndex) return stage
        const fields = stage.config_fields || defaultConfigFields(stage.format)
        return {
          ...stage,
          config_fields: {
            ...fields,
            round_best_of: (fields.round_best_of || []).filter((_, i) => i !== rowIndex),
          },
        }
      }),
    )
  }

  function addGroup() {
    commitStages((current) =>
      current.map((stage, index) =>
        index === resolvedStageIndex
          ? {
              ...stage,
              groups: [
                ...(stage.groups || []),
                createAuthoringGroup(`Group ${String.fromCharCode(65 + (stage.groups || []).length)}`),
              ],
            }
          : stage,
      ),
    )
  }

  function updateGroup(groupIndex, name) {
    commitStages((current) =>
      current.map((stage, index) => {
        if (index !== resolvedStageIndex) return stage
        return {
          ...stage,
          groups: (stage.groups || []).map((group, gIndex) => (gIndex === groupIndex ? { ...group, name } : group)),
        }
      }),
    )
  }

  function removeGroup(groupIndex) {
    commitStages((current) =>
      current.map((stage, index) =>
        index === resolvedStageIndex
          ? { ...stage, groups: (stage.groups || []).filter((_, gIndex) => gIndex !== groupIndex) }
          : stage,
      ),
    )
  }

  function handleAddStage() {
    const next = appendStage(stages)
    commitStages(next)
    setSelectedStageId(next[next.length - 1]?.id ?? null)
    setSelectedEdgeId(null)
  }

  function handleRemoveStage() {
    if (stages.length <= 1) return
    commitStages(removeStageAt(stages, resolvedStageIndex))
    setSelectedEdgeId(null)
  }

  function handleReorderStage(fromIndex, toIndex) {
    if (reorderDisabled) return
    const next = reorderStages(stages, fromIndex, toIndex, {
      qualifierSpots,
      berthRecipes,
      hostSites,
    })
    const snapshot = cloneStages(stages)
    const authoring = {
      stages: snapshot,
      qualifierSpots: structuredClone(qualifierSpots || []),
      berthRecipes: structuredClone(berthRecipes || []),
      hostSites: structuredClone(hostSites || []),
    }
    setHistory((current) => [...current, { stages: snapshot, authoring }].slice(-40))
    if (onAuthoringChange) {
      onAuthoringChange(next)
    } else {
      onStagesChange(next.stages)
    }
    setSelectedEdgeId(null)
  }

  function handleWireAdvancement() {
    const toIndex = Number.parseInt(connectToIndex, 10)
    if (!Number.isFinite(toIndex)) return
    commitStages((current) => addAdvancementEdge(current, resolvedStageIndex, toIndex))
    setConnectToIndex('')
  }

  function applyPreset() {
    const next = stagesForPreset(presetId)
    if (!next) return
    commitStages(next)
    setSelectedStageId(next[0]?.id ?? null)
    setSelectedEdgeId(null)
    setPositions({})
    setPresetId('')
  }

  function addBlankRule() {
    commitStages((current) =>
      current.map((stage, index) =>
        index === resolvedStageIndex
          ? {
              ...stage,
              advancement_rules: [
                ...(stage.advancement_rules || []),
                createAuthoringAdvancementRule({
                  to_stage: stages.length > resolvedStageIndex + 1 ? String(resolvedStageIndex + 2) : '',
                }),
              ],
            }
          : stage,
      ),
    )
  }

  function patchEdge(field, value) {
    if (!selectedRuleRef) return
    commitStages((current) =>
      updateAdvancementEdge(current, selectedRuleRef.stageIndex, selectedRuleRef.ruleIndex, field, value),
    )
  }

  function worldPoint(event) {
    const rect = canvasRef.current?.getBoundingClientRect()
    if (!rect) {
      return { x: 0, y: 0 }
    }
    return {
      x: event.clientX - rect.left - pan.x,
      y: event.clientY - rect.top - pan.y,
    }
  }

  function onCanvasPointerDown(event) {
    if (event.button !== 0) return
    if (event.target.closest('[data-stage-node]') || event.target.closest('[data-edge-hit]')) {
      return
    }
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      panX: pan.x,
      panY: pan.y,
    }
    event.currentTarget.setPointerCapture(event.pointerId)
  }

  function onCanvasPointerMove(event) {
    const drag = dragRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    setPan({
      x: drag.panX + (event.clientX - drag.startX),
      y: drag.panY + (event.clientY - drag.startY),
    })
  }

  function onCanvasPointerUp(event) {
    if (dragRef.current?.pointerId === event.pointerId) {
      dragRef.current = null
    }
  }

  function onNodePointerDown(event, node) {
    if (event.button !== 0) return
    if (event.target.closest('[data-connect-handle]') || event.target.closest('[data-edge-hit]')) {
      return
    }
    event.stopPropagation()
    const pos = layout[node.id]
    if (!pos) return
    nodeDragRef.current = {
      pointerId: event.pointerId,
      nodeId: node.id,
      stageIndex: node.stageIndex,
      startX: event.clientX,
      startY: event.clientY,
      originX: pos.x,
      originY: pos.y,
      moved: false,
    }
    event.currentTarget.setPointerCapture(event.pointerId)
  }

  function onNodePointerMove(event) {
    const drag = nodeDragRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    const dx = event.clientX - drag.startX
    const dy = event.clientY - drag.startY
    if (!drag.moved && Math.hypot(dx, dy) < 4) return
    drag.moved = true
    setPositions((prev) => {
      const base = Object.keys(prev).length ? prev : layout
      const current = base[drag.nodeId]
      if (!current) return prev
      return {
        ...base,
        [drag.nodeId]: { ...current, x: drag.originX + dx, y: drag.originY + dy },
      }
    })
  }

  function onNodePointerUp(event) {
    const drag = nodeDragRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    nodeDragRef.current = null
    if (!drag.moved) {
      selectStage(drag.stageIndex)
      return
    }
    // Layout only. Play order is stage sequence, not node position.
    setPositions((prev) => {
      const current = prev[drag.nodeId]
      if (!current) return prev
      return { ...prev, [drag.nodeId]: snapLayoutBox(current) }
    })
  }

  function onConnectPointerDown(event, node) {
    if (event.button !== 0) return
    event.stopPropagation()
    const point = worldPoint(event)
    connectRef.current = {
      pointerId: event.pointerId,
      fromIndex: node.stageIndex,
      fromId: node.id,
    }
    setDraftEdge({ fromId: node.id, x: point.x, y: point.y })
    event.currentTarget.setPointerCapture(event.pointerId)
  }

  function onConnectPointerMove(event) {
    const drag = connectRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    const point = worldPoint(event)
    setDraftEdge({ fromId: drag.fromId, x: point.x, y: point.y })
  }

  function onConnectPointerUp(event) {
    const drag = connectRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    connectRef.current = null
    const point = worldPoint(event)
    setDraftEdge(null)
    const target = graph.nodes.find((node) => {
      if (node.stageIndex === drag.fromIndex) return false
      const pos = layout[node.id]
      if (!pos) return false
      return point.x >= pos.x && point.x <= pos.x + pos.width && point.y >= pos.y && point.y <= pos.y + pos.height
    })
    if (!target) return
    commitStages((current) => addAdvancementEdge(current, drag.fromIndex, target.stageIndex))
  }

  const connectOptions = stages
    .map((stage, index) => ({ index, label: `Stage ${index + 1}: ${stage.name || 'Untitled'}` }))
    .filter((option) => option.index !== resolvedStageIndex)

  const selectedNodeIssues = selectedStage
    ? issues.filter((issue) => issue.stageIndex === resolvedStageIndex)
    : []

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-ink-muted">
          Drag a node to place it. Dragging does not change play order. Use Up and Down on the selected stage to
          reorder. Drag the dot on a stage to add an advancement edge. Undo steps back one edit.
        </p>
        <div className="flex flex-wrap gap-2">
          <ActionButton type="button" onClick={undo} disabled={!history.length}>
            Undo
          </ActionButton>
          <ActionButton type="button" onClick={handleAddStage}>
            Add stage
          </ActionButton>
          <ActionButton type="button" tone="danger" onClick={handleRemoveStage} disabled={stages.length <= 1}>
            Remove selected
          </ActionButton>
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-[220px]">
          <Field label="Preset">
            <SelectInput value={presetId} onChange={(event) => setPresetId(event.target.value)}>
              <option value="">Choose a start graph</option>
              {STAGE_GRAPH_PRESETS.map((preset) => (
                <option key={preset.id} value={preset.id}>
                  {preset.label}
                </option>
              ))}
            </SelectInput>
          </Field>
        </div>
        <ActionButton type="button" onClick={applyPreset} disabled={!presetId}>
          Apply preset
        </ActionButton>
      </div>

      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.4fr)_minmax(320px,0.9fr)]">
        <div
          ref={canvasRef}
          className="relative h-[min(85vh,920px)] min-h-[760px] touch-none overflow-hidden rounded-2xl border border-rule bg-paper-raised"
          onPointerDown={onCanvasPointerDown}
          onPointerMove={onCanvasPointerMove}
          onPointerUp={onCanvasPointerUp}
          onPointerCancel={onCanvasPointerUp}
        >
          <div
            className="absolute left-0 top-0 origin-top-left"
            style={{
              width: canvasSize.width,
              height: canvasSize.height,
              transform: `translate(${pan.x}px, ${pan.y}px)`,
            }}
          >
            <svg
              className="pointer-events-none absolute left-0 top-0"
              width={canvasSize.width}
              height={canvasSize.height}
              aria-hidden="true"
            >
              <defs>
                <marker id="stage-edge-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
                  <path d="M0,0 L6,3 L0,6 Z" className="fill-ink-faint" />
                </marker>
              </defs>
              {graph.edges.map((edge) => {
                const fromPos = layout[edge.fromNodeId]
                const toPos = layout[edge.toNodeId]
                if (!fromPos || !toPos) return null
                const path = edgePath(fromPos, toPos)
                const mid = {
                  x: (fromPos.x + fromPos.width / 2 + toPos.x + toPos.width / 2) / 2,
                  y: (fromPos.y + fromPos.height + toPos.y) / 2,
                }
                const active = selectedEdgeId === edge.id
                const edgeIssue = issueOnEdge(issues, edge)
                const labelWidth = 200
                const labelHeight = edgeIssue ? 48 : 28
                return (
                  <g key={edge.id}>
                    <path
                      d={path}
                      fill="none"
                      className={edgeIssue ? 'stroke-danger' : active ? 'stroke-link' : 'stroke-ink-faint'}
                      strokeWidth={active || edgeIssue ? 2.5 : 1.75}
                      markerEnd="url(#stage-edge-arrow)"
                    />
                    <foreignObject x={mid.x - labelWidth / 2} y={mid.y - labelHeight / 2} width={labelWidth} height={labelHeight}>
                      <button
                        type="button"
                        data-edge-hit="true"
                        title={edgeIssue ? `${edge.label}. ${edgeIssue.message}` : edge.label}
                        className={cx(
                          'pointer-events-auto w-full truncate rounded-full border px-2 py-0.5 text-left text-[10px] font-medium',
                          edgeIssue
                            ? 'border-danger bg-danger-soft text-danger'
                            : active
                              ? 'border-link bg-link/15 text-ink'
                              : 'border-rule bg-paper-raised text-ink-muted hover:border-link',
                        )}
                        onClick={(event) => {
                          event.stopPropagation()
                          setSelectedEdgeId(edge.id)
                          setSelectedStageId(stages[edge.fromStageIndex]?.id ?? null)
                        }}
                      >
                        <span className="block truncate">{edge.label}</span>
                        {edgeIssue ? (
                          <span data-edge-error="true" className="block truncate text-[10px]">
                            {edgeIssue.message}
                          </span>
                        ) : null}
                      </button>
                    </foreignObject>
                  </g>
                )
              })}
              {draftEdge && layout[draftEdge.fromId] ? (
                <path
                  d={`M ${nodeAnchor(layout[draftEdge.fromId], 'bottom').x} ${nodeAnchor(layout[draftEdge.fromId], 'bottom').y} L ${draftEdge.x} ${draftEdge.y}`}
                  fill="none"
                  className="stroke-link"
                  strokeWidth="1.75"
                  strokeDasharray="4 3"
                />
              ) : null}
            </svg>

            {graph.nodes.map((node) => {
              const pos = layout[node.id]
              if (!pos) return null
              const selected = resolvedStageIndex === node.stageIndex && selectedStageId === stages[node.stageIndex]?.id
              const nodeIssues = issuesOnNode(issues, graph.edges, node.stageIndex)
              return (
                <div
                  key={node.id}
                  data-stage-node="true"
                  className="absolute"
                  style={{ left: pos.x, top: pos.y, width: pos.width, minHeight: pos.height }}
                >
                  <button
                    type="button"
                    className={cx(
                      'h-full w-full rounded-2xl border px-3 py-3 text-left shadow-sm transition',
                      nodeIssues.length
                        ? 'border-danger bg-danger-soft/40'
                        : selected
                          ? 'border-link bg-link/10 ring-1 ring-link/40'
                          : 'border-rule bg-paper hover:border-link/60',
                    )}
                    style={{ minHeight: pos.height }}
                    onPointerDown={(event) => onNodePointerDown(event, node)}
                    onPointerMove={onNodePointerMove}
                    onPointerUp={onNodePointerUp}
                    onPointerCancel={onNodePointerUp}
                  >
                    <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                      Stage {node.stageNumber}
                    </p>
                    <p className="mt-1 truncate text-sm font-semibold text-ink">{node.name}</p>
                    <p className="mt-1 text-xs text-ink-muted">{FORMAT_LABELS[node.format] || node.format}</p>
                    {node.groupNames.length ? (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {node.groupNames.map((name) => (
                          <span
                            key={name}
                            className="rounded-md border border-rule bg-paper-raised px-1.5 py-0.5 text-[10px] text-ink-muted"
                          >
                            {name}
                          </span>
                        ))}
                      </div>
                    ) : (
                      <p className="mt-2 text-[11px] text-ink-faint">No groups</p>
                    )}
                    {node.ruleCount ? (
                      <p className="mt-2 text-[11px] text-ink-faint">
                        {node.ruleCount} advancement rule{node.ruleCount === 1 ? '' : 's'}
                      </p>
                    ) : null}
                    {nodeIssues.length ? (
                      <p data-stage-error="true" className="mt-2 text-[10px] leading-snug text-danger">
                        {nodeIssues[0].message}
                      </p>
                    ) : null}
                  </button>
                  <button
                    type="button"
                    data-connect-handle="true"
                    aria-label={`Draw advancement from stage ${node.stageNumber}`}
                    className="absolute -bottom-3 left-1/2 z-10 h-6 w-6 -translate-x-1/2 rounded-full border border-link bg-paper text-[10px] font-semibold text-link shadow-sm"
                    onPointerDown={(event) => onConnectPointerDown(event, node)}
                    onPointerMove={onConnectPointerMove}
                    onPointerUp={onConnectPointerUp}
                    onPointerCancel={onConnectPointerUp}
                  >
                    +
                  </button>
                </div>
              )
            })}
          </div>
        </div>

        <div className="sticky top-4 z-10 max-h-[calc(100vh-2rem)] space-y-4 overflow-y-auto rounded-2xl border border-rule bg-paper-raised p-4">
          {!selectedStage ? (
            <p className="text-sm text-ink-muted">Select a stage on the canvas.</p>
          ) : (
            <>
              <div className="sticky top-0 z-10 -mx-4 -mt-4 border-b border-rule bg-paper-raised px-4 py-3">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <p className="text-xs font-semibold uppercase tracking-[0.18em] text-ink-faint">
                      Inspector · Stage {resolvedStageIndex + 1}
                    </p>
                    <p className="mt-1 text-sm text-ink-muted">
                      {selectedStage.name || 'Untitled'} · {FORMAT_LABELS[selectedStage.format] || selectedStage.format}
                    </p>
                  </div>
                  <StageReorderButtons
                    index={resolvedStageIndex}
                    count={stages.length}
                    disabled={reorderDisabled}
                    onMove={handleReorderStage}
                  />
                </div>
                {reorderReason ? <p className="mt-2 text-sm text-ink-muted">{reorderReason}</p> : null}
                {selectedNodeIssues.length ? (
                  <p className="mt-2 text-xs text-danger" role="alert">
                    {selectedNodeIssues[0].message}
                  </p>
                ) : null}
              </div>

              {selectedRuleRef ? (
                <div className="space-y-3 rounded-xl border border-link/50 bg-link/5 p-3">
                  <p className="text-xs font-semibold uppercase tracking-[0.18em] text-ink-faint">
                    Advancement edge
                  </p>
                  <p className="text-sm font-medium text-ink">
                    {selectedEdge?.label || 'Rule is missing a destination on the canvas'}
                  </p>
                  {selectedEdge && issueOnEdge(issues, selectedEdge) ? (
                    <p className="text-xs text-danger" data-edge-error="true">
                      {issueOnEdge(issues, selectedEdge).message}
                    </p>
                  ) : null}
                  <div className="grid gap-3 sm:grid-cols-2">
                    <Field label="Type" tip={CREATE_TOURNAMENT_TIPS.advancementType}>
                      <SelectInput
                        aria-label="Advancement type"
                        value={selectedRuleRef.rule.qualifier_type}
                        onChange={(event) => patchEdge('qualifier_type', event.target.value)}
                      >
                        <option value="">Select type</option>
                        {selectedRuleRef.rule.qualifier_type &&
                        !advancementQualifierTypes.includes(selectedRuleRef.rule.qualifier_type) ? (
                          <option value={selectedRuleRef.rule.qualifier_type}>
                            {selectedRuleRef.rule.qualifier_type}
                          </option>
                        ) : null}
                        {advancementQualifierTypes.map((type) => (
                          <option key={type} value={type}>
                            {type}
                          </option>
                        ))}
                      </SelectInput>
                    </Field>
                    <Field label="Spots" tip={CREATE_TOURNAMENT_TIPS.advancementSpots}>
                      <TextInput
                        aria-label="Advancement spots"
                        type="number"
                        min="1"
                        value={selectedRuleRef.rule.spots}
                        onChange={(event) => patchEdge('spots', event.target.value)}
                      />
                    </Field>
                    <Field label="From group" tip={CREATE_TOURNAMENT_TIPS.fromGroup}>
                      <SelectInput
                        aria-label="Advancement from group"
                        value={selectedRuleRef.rule.from_group}
                        onChange={(event) => patchEdge('from_group', event.target.value)}
                      >
                        <option value="">Select group</option>
                        <option value={ALL_GROUPS_VALUE}>{ALL_GROUPS_VALUE}</option>
                        {stageGroupNameOptions(stages[selectedRuleRef.stageIndex]).map((name) => (
                          <option key={name} value={name}>
                            {name}
                          </option>
                        ))}
                      </SelectInput>
                    </Field>
                    <Field label="To stage #" tip={CREATE_TOURNAMENT_TIPS.toStage}>
                      <TextInput
                        aria-label="Advancement destination stage"
                        type="number"
                        min="1"
                        value={selectedRuleRef.rule.to_stage}
                        onChange={(event) => patchEdge('to_stage', event.target.value)}
                      />
                    </Field>
                    <Field label="To group" className="sm:col-span-2" tip={CREATE_TOURNAMENT_TIPS.toGroup}>
                      <SelectInput
                        aria-label="Advancement destination group"
                        value={selectedRuleRef.rule.to_group}
                        onChange={(event) => patchEdge('to_group', event.target.value)}
                      >
                        <option value="">None</option>
                        <option value={ALL_GROUPS_VALUE}>{ALL_GROUPS_VALUE}</option>
                        {destinationStageGroupNameOptions(stages, selectedRuleRef.rule.to_stage).map((name) => (
                          <option key={name} value={name}>
                            {name}
                          </option>
                        ))}
                      </SelectInput>
                    </Field>
                  </div>
                  <div className="flex justify-end">
                    <ActionButton
                      type="button"
                      tone="danger"
                      onClick={() => {
                        commitStages((current) =>
                          removeAdvancementEdge(current, selectedRuleRef.stageIndex, selectedRuleRef.ruleIndex),
                        )
                        setSelectedEdgeId(null)
                      }}
                    >
                      Remove edge
                    </ActionButton>
                  </div>
                </div>
              ) : null}

              <div className="grid gap-3">
                <Field label="Stage name">
                  <TextInput
                    value={selectedStage.name}
                    onChange={(event) => updateStageField('name', event.target.value)}
                    placeholder="Knockout Round"
                  />
                </Field>
                <Field label="Format" tip={CREATE_TOURNAMENT_TIPS.stageFormat}>
                  <SelectInput
                    value={selectedStage.format}
                    onChange={(event) => updateStageField('format', event.target.value)}
                  >
                    {stageFormatOptions.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="Status" tip={CREATE_TOURNAMENT_TIPS.stageStatus}>
                    <SelectInput
                      value={selectedStage.status}
                      onChange={(event) => updateStageField('status', event.target.value)}
                    >
                      {stageStatusOptions.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </SelectInput>
                  </Field>
                  <Field label="Bracket round" tip={CREATE_TOURNAMENT_TIPS.bracketRound}>
                    <TextInput
                      type="number"
                      min="1"
                      value={selectedStage.current_bracket_round}
                      onChange={(event) => updateStageField('current_bracket_round', event.target.value)}
                      placeholder="1"
                    />
                  </Field>
                </div>
              </div>

              <Field label="Stage settings">
                <StageConfigFields
                  format={selectedStage.format}
                  fields={selectedStage.config_fields || defaultConfigFields(selectedStage.format)}
                  onChange={updateConfigField}
                  onAddRoundBestOf={addRoundBestOf}
                  onUpdateRoundBestOf={updateRoundBestOf}
                  onRemoveRoundBestOf={removeRoundBestOf}
                />
              </Field>

              <div className="space-y-3 rounded-xl border border-rule p-3">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-[0.18em] text-ink-faint">Groups</p>
                  <ActionButton type="button" onClick={addGroup}>
                    Add group
                  </ActionButton>
                </div>
                {(selectedStage.groups || []).length ? (
                  (selectedStage.groups || []).map((group, groupIndex) => (
                    <div key={group.id || groupIndex} className="flex items-end gap-2">
                      <div className="min-w-0 flex-1">
                        <TextInput
                          value={group.name}
                          onChange={(event) => updateGroup(groupIndex, event.target.value)}
                          placeholder="Group A"
                        />
                      </div>
                      <ActionButton type="button" tone="danger" onClick={() => removeGroup(groupIndex)}>
                        Remove
                      </ActionButton>
                    </div>
                  ))
                ) : (
                  <p className="text-sm text-ink-faint">No groups — fine for brackets; required for pool/Swiss.</p>
                )}
              </div>

              <div className="space-y-3 rounded-xl border border-rule p-3">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-[0.18em] text-ink-faint">Advancement</p>
                  <ActionButton type="button" onClick={addBlankRule}>
                    Add rule
                  </ActionButton>
                </div>

                {connectOptions.length ? (
                  <div className="flex flex-wrap items-end gap-2">
                    <div className="min-w-[180px] flex-1">
                      <Field label="Wire to stage">
                        <SelectInput value={connectToIndex} onChange={(event) => setConnectToIndex(event.target.value)}>
                          <option value="">Select destination</option>
                          {connectOptions.map((option) => (
                            <option key={option.index} value={String(option.index)}>
                              {option.label}
                            </option>
                          ))}
                        </SelectInput>
                      </Field>
                    </div>
                    <ActionButton type="button" onClick={handleWireAdvancement} disabled={connectToIndex === ''}>
                      Connect
                    </ActionButton>
                  </div>
                ) : null}

                {(selectedStage.advancement_rules || []).length ? (
                  (selectedStage.advancement_rules || []).map((rule, ruleIndex) => {
                    const edgeId =
                      rule.id != null && rule.id !== ''
                        ? `edge:${rule.id}`
                        : `edge:${resolvedStageIndex}:${ruleIndex}`
                    const highlighted = selectedEdgeId === edgeId
                    return (
                      <div
                        key={rule.id || ruleIndex}
                        className={cx(
                          'space-y-3 rounded-xl border p-3',
                          highlighted ? 'border-link bg-link/5' : 'border-rule',
                        )}
                      >
                        <div className="grid gap-3 sm:grid-cols-2">
                          <Field label="From group" tip={CREATE_TOURNAMENT_TIPS.fromGroup}>
                            <SelectInput
                              value={rule.from_group}
                              onChange={(event) =>
                                commitStages((current) =>
                                  updateAdvancementEdge(
                                    current,
                                    resolvedStageIndex,
                                    ruleIndex,
                                    'from_group',
                                    event.target.value,
                                  ),
                                )
                              }
                            >
                              <option value="">Select group</option>
                              <option value={ALL_GROUPS_VALUE}>{ALL_GROUPS_VALUE}</option>
                              {stageGroupNameOptions(selectedStage).map((name) => (
                                <option key={name} value={name}>
                                  {name}
                                </option>
                              ))}
                            </SelectInput>
                          </Field>
                          <Field label="Type" tip={CREATE_TOURNAMENT_TIPS.advancementType}>
                            <SelectInput
                              value={rule.qualifier_type}
                              onChange={(event) =>
                                commitStages((current) =>
                                  updateAdvancementEdge(
                                    current,
                                    resolvedStageIndex,
                                    ruleIndex,
                                    'qualifier_type',
                                    event.target.value,
                                  ),
                                )
                              }
                            >
                              <option value="">Select type</option>
                              {rule.qualifier_type && !advancementQualifierTypes.includes(rule.qualifier_type) ? (
                                <option value={rule.qualifier_type}>{rule.qualifier_type}</option>
                              ) : null}
                              {advancementQualifierTypes.map((type) => (
                                <option key={type} value={type}>
                                  {type}
                                </option>
                              ))}
                            </SelectInput>
                          </Field>
                          <Field label="Spots" tip={CREATE_TOURNAMENT_TIPS.advancementSpots}>
                            <TextInput
                              type="number"
                              min="1"
                              value={rule.spots}
                              onChange={(event) =>
                                commitStages((current) =>
                                  updateAdvancementEdge(current, resolvedStageIndex, ruleIndex, 'spots', event.target.value),
                                )
                              }
                            />
                          </Field>
                          <Field label="To stage #" tip={CREATE_TOURNAMENT_TIPS.toStage}>
                            <TextInput
                              type="number"
                              min="1"
                              value={rule.to_stage}
                              onChange={(event) =>
                                commitStages((current) =>
                                  updateAdvancementEdge(
                                    current,
                                    resolvedStageIndex,
                                    ruleIndex,
                                    'to_stage',
                                    event.target.value,
                                  ),
                                )
                              }
                            />
                          </Field>
                          <Field label="To group" className="sm:col-span-2" tip={CREATE_TOURNAMENT_TIPS.toGroup}>
                            <SelectInput
                              value={rule.to_group}
                              onChange={(event) =>
                                commitStages((current) =>
                                  updateAdvancementEdge(
                                    current,
                                    resolvedStageIndex,
                                    ruleIndex,
                                    'to_group',
                                    event.target.value,
                                  ),
                                )
                              }
                            >
                              <option value="">None</option>
                              <option value={ALL_GROUPS_VALUE}>{ALL_GROUPS_VALUE}</option>
                              {destinationStageGroupNameOptions(stages, rule.to_stage).map((name) => (
                                <option key={name} value={name}>
                                  {name}
                                </option>
                              ))}
                            </SelectInput>
                          </Field>
                        </div>
                        <div className="flex justify-end">
                          <ActionButton
                            type="button"
                            tone="danger"
                            onClick={() =>
                              commitStages((current) => removeAdvancementEdge(current, resolvedStageIndex, ruleIndex))
                            }
                          >
                            Remove rule
                          </ActionButton>
                        </div>
                      </div>
                    )
                  })
                ) : (
                  <p className="text-sm text-ink-faint">
                    No advancement rules. Draw from the stage dot, use Connect, or Add rule when this stage feeds a
                    later stage.
                  </p>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
