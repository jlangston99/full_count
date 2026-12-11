/*
 * FILE GUIDE — WinsByGameChart.jsx
 * What this is: Multi-series cumulative wins vs each club's games played.
 * What the user sees: Playoff-team win races on league detail, with per-club legend toggles and zoom.
 * API endpoints: None; uses schedule + standings rows from the parent page
 */
// --- Section: Imports ---
import { useMemo, useRef, useState } from 'react'

import { getBrandColors, teamName } from '../lib/format.js'
import { groupStandingsRows } from '../lib/standings.js'
import { buildTeamWinSeries, filterGamesForSeason, isPlayoffTeam } from '../lib/winsByGameChart.js'

// --- Section: Constants ---
const CHART_WIDTH = 720
const CHART_HEIGHT = 280
const PAD = { top: 18, right: 88, bottom: 40, left: 44 }
const CHART_FRAME_CLASS =
  'h-auto w-full max-w-none touch-none border border-rule bg-paper-deep'
const CHART_EMPTY_CLASS =
  'flex aspect-[720/280] w-full items-center justify-center border border-dashed border-rule-strong bg-paper-deep/40 text-xs text-ink-faint'
const MIN_ZOOM = 1
const MAX_ZOOM = 6
const ZOOM_STEP = 1.25
const LABEL_MIN_GAP = 13
const FALLBACK_COLORS = [
  '#9b1b1e',
  '#1e3a5f',
  '#166534',
  '#92400e',
  '#57534e',
  '#9f1239',
  '#0f2744',
  '#78716c',
  '#a16207',
  '#44403c',
  '#b91c1c',
  '#365314',
]
const STROKE_DASHES = [null, '5 3', '2 2', '7 3 2 3', '1 2', '8 2']

/**
 * Inner plot box size.
 */
function innerBox() {
  return {
    width: CHART_WIDTH - PAD.left - PAD.right,
    height: CHART_HEIGHT - PAD.top - PAD.bottom,
  }
}

/**
 * Nice Y tick scale for win counts.
 */
function niceScale(min, max, tickCount = 5) {
  if (min === max) {
    const pad = Math.max(1, Math.abs(min) * 0.1 || 1)
    const niceMin = Math.max(0, min - pad)
    const niceMax = max + pad
    return { min: niceMin, max: niceMax, ticks: [niceMin, max, niceMax] }
  }

  const span = max - min
  const rawStep = span / Math.max(1, tickCount - 1)
  const magnitude = 10 ** Math.floor(Math.log10(rawStep || 1))
  const normalized = rawStep / magnitude
  let step
  if (normalized <= 1) {
    step = magnitude
  } else if (normalized <= 2) {
    step = 2 * magnitude
  } else if (normalized <= 5) {
    step = 5 * magnitude
  } else {
    step = 10 * magnitude
  }

  const niceMin = Math.max(0, Math.floor(min / step) * step)
  const niceMax = Math.ceil(max / step) * step
  const ticks = []
  for (let value = niceMin; value <= niceMax + step * 0.001; value += step) {
    ticks.push(Number(value.toFixed(6)))
  }
  return { min: niceMin, max: niceMax, ticks }
}

/**
 * Map a win total onto the Y axis.
 */
function yForValue(value, scale, innerHeight) {
  const span = Math.max(1, scale.max - scale.min)
  const ratio = (value - scale.min) / span
  return PAD.top + innerHeight - ratio * innerHeight
}

/**
 * Map a club's games-played onto the X axis.
 */
function xForGp(gp, maxGp, innerWidth) {
  if (maxGp <= 1) {
    return PAD.left + innerWidth / 2
  }
  return PAD.left + (gp / maxGp) * innerWidth
}

/**
 * Build an SVG path for one team's cumulative win series.
 */
function buildLinePath(points, { maxGp, yScale }) {
  if (!points.length) {
    return ''
  }
  const { width: innerWidth, height: innerHeight } = innerBox()
  return points
    .map((point, index) => {
      const x = xForGp(point.gp, maxGp, innerWidth)
      const y = yForValue(point.wins, yScale, innerHeight)
      return `${index === 0 ? 'M' : 'L'} ${x.toFixed(1)} ${y.toFixed(1)}`
    })
    .join(' ')
}

/**
 * Sparse X ticks across 0..maxGp.
 */
function pickXTicks(maxGp, count = 5) {
  if (maxGp <= 0) {
    return [0]
  }
  if (maxGp <= count) {
    return Array.from({ length: maxGp + 1 }, (_, index) => index)
  }
  const ticks = [0]
  const step = Math.max(1, Math.round(maxGp / (count - 1)))
  for (let value = step; value < maxGp; value += step) {
    ticks.push(value)
  }
  if (ticks[ticks.length - 1] !== maxGp) {
    ticks.push(maxGp)
  }
  return ticks
}

/**
 * Stroke color from team brand, with a stable palette fallback.
 */
function seriesColor(team, index) {
  const { secondary, tertiary, primary } = getBrandColors(team)
  const candidate = secondary || tertiary || primary
  if (candidate && candidate.toLowerCase() !== '#1c1917' && candidate.toLowerCase() !== '#0f172a' && candidate.toLowerCase() !== '#155e75') {
    return candidate
  }
  return FALLBACK_COLORS[index % FALLBACK_COLORS.length]
}

/**
 * Clamp pan so the zoomed view stays within the chart bounds.
 */
function clampPan(panX, panY, zoom) {
  const maxX = CHART_WIDTH * (1 - 1 / zoom)
  const maxY = CHART_HEIGHT * (1 - 1 / zoom)
  return {
    panX: Math.min(Math.max(0, panX), Math.max(0, maxX)),
    panY: Math.min(Math.max(0, panY), Math.max(0, maxY)),
  }
}

/**
 * Estimate label width for collision packing (abbr + wins).
 */
function estimateLabelWidth(text) {
  return Math.max(28, String(text || '').length * 6.1 + 10)
}

/**
 * Push overlapping end labels apart so bunched clubs stay readable.
 */
function layoutEndLabels(series, { top, bottom }) {
  const candidates = series
    .filter((item) => item.endX != null && item.endY != null)
    .map((item) => ({
      ...item,
      labelText: `${item.abbr} ${item.endWins}`,
      labelY: item.endY,
    }))
    .sort((left, right) => left.endY - right.endY)

  for (let index = 1; index < candidates.length; index += 1) {
    const prev = candidates[index - 1]
    const current = candidates[index]
    const minY = prev.labelY + LABEL_MIN_GAP
    if (current.labelY < minY) {
      current.labelY = minY
    }
  }

  for (let index = candidates.length - 2; index >= 0; index -= 1) {
    const next = candidates[index + 1]
    const current = candidates[index]
    const maxY = next.labelY - LABEL_MIN_GAP
    if (current.labelY > maxY) {
      current.labelY = maxY
    }
  }

  for (const item of candidates) {
    item.labelY = Math.min(bottom - 4, Math.max(top + 8, item.labelY))
    item.labelX = item.endX + 8
    item.labelWidth = estimateLabelWidth(item.labelText)
  }

  // Second pass: if still stacked past the plot, stagger X slightly.
  for (let index = 1; index < candidates.length; index += 1) {
    const prev = candidates[index - 1]
    const current = candidates[index]
    if (Math.abs(current.labelY - prev.labelY) < LABEL_MIN_GAP - 0.5) {
      current.labelX = prev.labelX + Math.min(18, Math.max(10, prev.labelWidth * 0.35))
      current.labelY = Math.min(bottom - 4, prev.labelY + LABEL_MIN_GAP)
    }
  }

  return candidates
}

/**
 * Teams visible for the current standings grouping (all groups in that view).
 */
function teamsInStandingsView(standingsRows, groupMode, groupOptions) {
  const groups = groupStandingsRows(standingsRows, groupMode, groupOptions)
  const seen = new Set()
  const teams = []
  for (const group of groups) {
    for (const row of group.rows || []) {
      if (row?.id == null || seen.has(row.id)) {
        continue
      }
      seen.add(row.id)
      teams.push(row)
    }
  }
  return teams
}

/**
 * React component: Wins By Game Chart.
 */
function WinsByGameChart({
  games = [],
  standingsRows = [],
  groupMode = 'league',
  groupOptions = {},
  season = null,
}) {
  const svgRef = useRef(null)
  const [enabledIds, setEnabledIds] = useState(() => new Set())
  const [focusId, setFocusId] = useState(null)
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ panX: 0, panY: 0 })
  const dragRef = useRef(null)

  const seasonGames = useMemo(() => filterGamesForSeason(games, season), [games, season])

  const viewTeams = useMemo(
    () => teamsInStandingsView(standingsRows, groupMode, groupOptions),
    [standingsRows, groupMode, groupOptions],
  )

  const playoffIds = useMemo(() => {
    const ids = new Set(viewTeams.filter(isPlayoffTeam).map((row) => row.id))
    if (ids.size) {
      return ids
    }
    // No playoff zones yet — treat current view leaders as the default field.
    return new Set(
      viewTeams
        .slice()
        .sort((left, right) => {
          const pctDelta = (right.win_pct || 0) - (left.win_pct || 0)
          if (pctDelta !== 0) {
            return pctDelta
          }
          return (right.wins || 0) - (left.wins || 0)
        })
        .slice(0, Math.max(1, Math.min(4, viewTeams.length)))
        .map((row) => row.id),
    )
  }, [viewTeams])

  const playoffKey = useMemo(() => [...playoffIds].sort().join(','), [playoffIds])
  const viewKey = useMemo(() => viewTeams.map((row) => row.id).join(','), [viewTeams])
  const chartResetKey = `${playoffKey}|${viewKey}`
  const [seenChartResetKey, setSeenChartResetKey] = useState(chartResetKey)
  if (seenChartResetKey !== chartResetKey) {
    setSeenChartResetKey(chartResetKey)
    setEnabledIds(new Set(playoffIds))
    setFocusId(null)
    setZoom(1)
    setPan({ panX: 0, panY: 0 })
  }

  // Always list every club in the standings view (SIM-34); playoff/leaders start enabled.
  const legendTeams = viewTeams

  const chart = useMemo(() => {
    if (!viewTeams.length) {
      return null
    }

    const visibleTeams = viewTeams.filter((row) => enabledIds.has(row.id))
    if (!visibleTeams.length) {
      return { empty: true, reason: 'No clubs selected — click a team below to show it.' }
    }

    const teamIds = visibleTeams.map((row) => row.id)
    const seriesById = buildTeamWinSeries(seasonGames, teamIds)
    const maxGp = Math.max(0, ...teamIds.map((id) => seriesById[id]?.length || 0))
    const maxWins = Math.max(
      0,
      ...teamIds.flatMap((id) => (seriesById[id] || []).map((point) => point.wins)),
    )
    if (maxGp <= 0) {
      return { empty: true, reason: 'No completed games yet.' }
    }

    const yScale = niceScale(0, Math.max(1, maxWins), 5)
    const { width: innerWidth, height: innerHeight } = innerBox()

    const series = visibleTeams.map((team, index) => {
      const points = seriesById[team.id] || []
      const color = seriesColor(team, index)
      const last = points[points.length - 1]
      const abbr = team.abbreviation || team.team_abbreviation || teamName(team).slice(0, 3).toUpperCase()
      return {
        id: team.id,
        abbr,
        name: teamName(team),
        color,
        dash: STROKE_DASHES[index % STROKE_DASHES.length],
        path: buildLinePath(points, { maxGp, yScale }),
        endX: last ? xForGp(last.gp, maxGp, innerWidth) : null,
        endY: last != null ? yForValue(last.wins, yScale, innerHeight) : null,
        endWins: last?.wins ?? null,
        isPlayoff: playoffIds.has(team.id),
      }
    })

    const labels = layoutEndLabels(series, {
      top: PAD.top,
      bottom: CHART_HEIGHT - PAD.bottom,
    })

    return {
      yScale,
      maxGp,
      xTicks: pickXTicks(maxGp),
      series,
      labels,
      innerWidth,
      innerHeight,
    }
  }, [viewTeams, enabledIds, playoffIds, seasonGames])

  const legendMeta = useMemo(() => {
    return legendTeams.map((team, index) => {
      const color = seriesColor(team, index)
      const abbr = team.abbreviation || team.team_abbreviation || teamName(team).slice(0, 3).toUpperCase()
      return {
        id: team.id,
        abbr,
        name: teamName(team),
        color,
        enabled: enabledIds.has(team.id),
        isPlayoff: playoffIds.has(team.id),
      }
    })
  }, [legendTeams, enabledIds, playoffIds])

  function toggleTeam(teamId) {
    setEnabledIds((current) => {
      const next = new Set(current)
      if (next.has(teamId)) {
        next.delete(teamId)
      } else {
        next.add(teamId)
      }
      return next
    })
  }

  function applyZoom(nextZoom, anchorX = CHART_WIDTH / 2, anchorY = CHART_HEIGHT / 2) {
    const clamped = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, nextZoom))
    const ratio = clamped / zoom
    setZoom(clamped)
    setPan((prevPan) =>
      clampPan(anchorX - (anchorX - prevPan.panX) * ratio, anchorY - (anchorY - prevPan.panY) * ratio, clamped),
    )
  }

  function resetZoom() {
    setZoom(1)
    setPan({ panX: 0, panY: 0 })
  }

  function clientToSvgPoint(clientX, clientY) {
    const svg = svgRef.current
    if (!svg) {
      return { x: CHART_WIDTH / 2, y: CHART_HEIGHT / 2 }
    }
    const rect = svg.getBoundingClientRect()
    const localX = ((clientX - rect.left) / Math.max(1, rect.width)) * CHART_WIDTH
    const localY = ((clientY - rect.top) / Math.max(1, rect.height)) * CHART_HEIGHT
    return {
      x: pan.panX + localX / zoom,
      y: pan.panY + localY / zoom,
    }
  }

  function onWheel(event) {
    event.preventDefault()
    const point = clientToSvgPoint(event.clientX, event.clientY)
    const factor = event.deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP
    applyZoom(zoom * factor, point.x, point.y)
  }

  function onPointerDown(event) {
    if (zoom <= 1 || event.button !== 0) {
      return
    }
    event.currentTarget.setPointerCapture(event.pointerId)
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originPanX: pan.panX,
      originPanY: pan.panY,
    }
  }

  function onPointerMove(event) {
    const drag = dragRef.current
    if (!drag || drag.pointerId !== event.pointerId) {
      return
    }
    const svg = svgRef.current
    if (!svg) {
      return
    }
    const rect = svg.getBoundingClientRect()
    const dx = ((event.clientX - drag.startX) / Math.max(1, rect.width)) * CHART_WIDTH
    const dy = ((event.clientY - drag.startY) / Math.max(1, rect.height)) * CHART_HEIGHT
    setPan(clampPan(drag.originPanX - dx / zoom, drag.originPanY - dy / zoom, zoom))
  }

  function onPointerUp(event) {
    if (dragRef.current?.pointerId === event.pointerId) {
      dragRef.current = null
    }
  }

  if (!viewTeams.length) {
    return <div className={CHART_EMPTY_CLASS}>No clubs in this standings view.</div>
  }

  const viewBox = `${pan.panX} ${pan.panY} ${CHART_WIDTH / zoom} ${CHART_HEIGHT / zoom}`

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-[11px] text-ink-faint">
          X axis is each club&apos;s own games played. Hover a line or legend chip to isolate it when
          clubs bunch up. Click a team to show or hide it. Scroll or use buttons to zoom; drag when
          zoomed to pan.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center gap-1">
            <button
              type="button"
              onClick={() => applyZoom(zoom / ZOOM_STEP)}
              disabled={zoom <= MIN_ZOOM}
              className="rounded-md border border-rule bg-paper-raised px-2 py-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-ink disabled:cursor-not-allowed disabled:opacity-40"
              aria-label="Zoom out"
            >
              −
            </button>
            <button
              type="button"
              onClick={() => applyZoom(zoom * ZOOM_STEP)}
              disabled={zoom >= MAX_ZOOM}
              className="rounded-md border border-rule bg-paper-raised px-2 py-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-ink disabled:cursor-not-allowed disabled:opacity-40"
              aria-label="Zoom in"
            >
              +
            </button>
            <button
              type="button"
              onClick={resetZoom}
              disabled={zoom === 1 && pan.panX === 0 && pan.panY === 0}
              className="rounded-md border border-rule bg-paper-raised px-2 py-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-ink disabled:cursor-not-allowed disabled:opacity-40"
            >
              Reset
            </button>
            <span className="tabular-nums text-[11px] text-ink-faint">{Math.round(zoom * 100)}%</span>
          </div>
        </div>
      </div>

      {!chart || chart.empty ? (
        <div className={CHART_EMPTY_CLASS}>{chart?.reason || 'No completed games yet.'}</div>
      ) : (
        <svg
          ref={svgRef}
          viewBox={viewBox}
          className={`${CHART_FRAME_CLASS} ${zoom > 1 ? 'cursor-grab active:cursor-grabbing' : ''}`}
          role="img"
          aria-label="Cumulative wins by games played"
          onWheel={onWheel}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
        >
          {chart.yScale.ticks.map((tick) => {
            const y = yForValue(tick, chart.yScale, chart.innerHeight)
            return (
              <g key={`grid-${tick}`}>
                <line
                  x1={PAD.left}
                  y1={y}
                  x2={CHART_WIDTH - PAD.right}
                  y2={y}
                  stroke="var(--rule)"
                  strokeWidth="1"
                />
                <text
                  x={PAD.left - 8}
                  y={y + 3}
                  textAnchor="end"
                  fill="var(--ink-faint)"
                  fontSize="10"
                  className="tabular-nums"
                >
                  {Math.round(tick)}
                </text>
              </g>
            )
          })}

          <line
            x1={PAD.left}
            y1={CHART_HEIGHT - PAD.bottom}
            x2={CHART_WIDTH - PAD.right}
            y2={CHART_HEIGHT - PAD.bottom}
            stroke="var(--rule-strong)"
            strokeWidth="1"
          />
          <line
            x1={PAD.left}
            y1={PAD.top}
            x2={PAD.left}
            y2={CHART_HEIGHT - PAD.bottom}
            stroke="var(--rule-strong)"
            strokeWidth="1"
          />

          {chart.xTicks.map((tick) => {
            const x = xForGp(tick, chart.maxGp, chart.innerWidth)
            return (
              <text
                key={`x-${tick}`}
                x={x}
                y={CHART_HEIGHT - PAD.bottom + 14}
                textAnchor="middle"
                fill="var(--ink-faint)"
                fontSize="10"
                className="tabular-nums"
              >
                {tick}
              </text>
            )
          })}

          <text
            x={(PAD.left + CHART_WIDTH - PAD.right) / 2}
            y={CHART_HEIGHT - 4}
            textAnchor="middle"
            fill="var(--ink-muted)"
            fontSize="10"
            fontWeight="600"
          >
            Club games played
          </text>
          <text
            x={12}
            y={(PAD.top + CHART_HEIGHT - PAD.bottom) / 2}
            textAnchor="middle"
            fill="var(--ink-muted)"
            fontSize="10"
            fontWeight="600"
            transform={`rotate(-90 12 ${(PAD.top + CHART_HEIGHT - PAD.bottom) / 2})`}
          >
            Wins
          </text>

          {chart.series.map((series) => {
            if (!series.path) {
              return null
            }
            const focused = focusId == null || focusId === series.id
            const dimmed = focusId != null && focusId !== series.id
            const strokeWidth = focused
              ? (series.isPlayoff ? 2.75 : 2.25) * (focusId === series.id ? 1.15 : 1)
              : 1.15
            return (
              <g
                key={series.id}
                opacity={dimmed ? 0.18 : 1}
                onMouseEnter={() => setFocusId(series.id)}
                onMouseLeave={() => setFocusId(null)}
                style={{ cursor: 'pointer' }}
              >
                {/* Wider invisible hit target for bunched lines */}
                <path
                  d={series.path}
                  fill="none"
                  stroke="transparent"
                  strokeWidth="12"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                <path
                  d={series.path}
                  fill="none"
                  stroke={series.color}
                  strokeWidth={strokeWidth}
                  strokeDasharray={series.dash || undefined}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                {series.endX != null && series.endY != null ? (
                  <circle
                    cx={series.endX}
                    cy={series.endY}
                    r={focusId === series.id ? 4.5 : 3.25}
                    fill={series.color}
                    stroke="var(--paper-raised)"
                    strokeWidth="1"
                  />
                ) : null}
              </g>
            )
          })}

          {chart.labels.map((label) => {
            const dimmed = focusId != null && focusId !== label.id
            const focused = focusId === label.id
            const labelHeight = 12
            return (
              <g
                key={`label-${label.id}`}
                opacity={dimmed ? 0.2 : 1}
                onMouseEnter={() => setFocusId(label.id)}
                onMouseLeave={() => setFocusId(null)}
                style={{ cursor: 'pointer' }}
              >
                {Math.abs(label.labelY - label.endY) > 1.5 || Math.abs(label.labelX - (label.endX + 8)) > 1 ? (
                  <path
                    d={`M ${label.endX + 3.5} ${label.endY} L ${label.labelX - 2} ${label.labelY}`}
                    fill="none"
                    stroke={label.color}
                    strokeWidth="1"
                    strokeOpacity="0.55"
                  />
                ) : null}
                <rect
                  x={label.labelX - 3}
                  y={label.labelY - labelHeight + 3}
                  width={label.labelWidth}
                  height={labelHeight}
                  rx="3"
                  fill="var(--paper-raised)"
                  stroke={label.color}
                  strokeWidth={focused ? 1.25 : 0.75}
                  strokeOpacity={focused ? 0.95 : 0.55}
                />
                <text
                  x={label.labelX}
                  y={label.labelY}
                  fill={label.color}
                  fontSize={focused ? 10 : 9}
                  fontWeight="700"
                  className="tabular-nums"
                >
                  {label.labelText}
                </text>
                {focused ? (
                  <text
                    x={label.labelX}
                    y={label.labelY + 12}
                    fill="var(--ink-muted)"
                    fontSize="8"
                    fontWeight="600"
                  >
                    {label.name}
                  </text>
                ) : null}
              </g>
            )
          })}
        </svg>
      )}

      <div className="flex flex-wrap gap-x-2 gap-y-2" onMouseLeave={() => setFocusId(null)}>
        {legendMeta.map((series) => (
          <button
            key={`legend-${series.id}`}
            type="button"
            onClick={() => toggleTeam(series.id)}
            onMouseEnter={() => setFocusId(series.enabled ? series.id : null)}
            className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] font-semibold uppercase tracking-[0.14em] transition ${
              series.enabled
                ? focusId === series.id
                  ? 'border-link bg-paper-deep text-ink'
                  : 'border-rule-strong bg-paper-raised text-ink'
                : 'border-rule bg-paper-deep/40 text-ink-faint line-through'
            }`}
            title={`${series.enabled ? 'Hide' : 'Show'} ${series.name}`}
            aria-pressed={series.enabled}
          >
            <span
              className="h-2 w-2 rounded-full"
              style={{ backgroundColor: series.enabled ? series.color : 'var(--chart-muted)' }}
              aria-hidden
            />
            {series.abbr}
          </button>
        ))}
      </div>
    </div>
  )
}

export default WinsByGameChart
