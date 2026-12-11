/*
 * FILE GUIDE — SkillsTimelineChart.jsx
 * What this is: Multi-series line chart of player scouting grades over seasons.
 * What the user sees: A larger 20–80 career curve; scroll to zoom seasons, drag to pan.
 * API endpoints: None; uses skills_history rows from the player payload
 */
// --- Section: Imports ---
import { useEffect, useMemo, useRef, useState } from 'react'

import { isPitcher, skillLabel } from '../lib/format.js'
import { SCOUT_MAX, SCOUT_MIN } from '../lib/scoutScale.js'


// --- Section: Constants ---
const CHART_WIDTH = 920
const CHART_HEIGHT = 400
const PAD = { top: 22, right: 48, bottom: 44, left: 56 }

const FIELDING_SERIES = ['field_range', 'arm', 'glove']
const HITTER_SERIES = ['overall', 'contact', 'power', 'eye', 'speed', 'defense', ...FIELDING_SERIES]
const PITCHER_SERIES = ['overall', 'stuff', 'control', 'velocity', 'stamina', 'defense', ...FIELDING_SERIES]

const SERIES_COLORS = {
  overall: 'var(--accent)',
  contact: 'var(--navy)',
  power: 'var(--warning)',
  eye: 'var(--success)',
  speed: 'var(--ink-muted)',
  defense: 'var(--ink-faint)',
  field_range: 'var(--teal)',
  arm: 'var(--caution)',
  glove: 'var(--link)',
  stuff: 'var(--danger)',
  control: 'var(--navy)',
  velocity: 'var(--accent)',
  stamina: 'var(--success)',
}

const DEFAULT_HITTER = ['overall', 'contact', 'power']
const DEFAULT_PITCHER = ['overall', 'stuff', 'control']

/** Fixed 20–80 scouting scale; values outside still plot past the axis. */
const SKILL_Y_SCALE = { min: SCOUT_MIN, max: SCOUT_MAX, ticks: [20, 30, 40, 50, 60, 70, 80] }

const MIN_SPAN = 1

/**
 * Available Series For Position.
 */
function seriesForPosition(position, isTwoWay = false) {
  if (isTwoWay) {
    return [...new Set([...HITTER_SERIES, ...PITCHER_SERIES])]
  }
  return isPitcher(position) ? PITCHER_SERIES : HITTER_SERIES
}

/**
 * Default Selected Series.
 */
function defaultSelection(position, isTwoWay = false) {
  if (isTwoWay) {
    return new Set(['overall', 'contact', 'stuff'])
  }
  return new Set(isPitcher(position) ? DEFAULT_PITCHER : DEFAULT_HITTER)
}

/**
 * Inner Box.
 */
function innerBox() {
  return {
    width: CHART_WIDTH - PAD.left - PAD.right,
    height: CHART_HEIGHT - PAD.top - PAD.bottom,
  }
}

/**
 * Y For Value.
 */
function yForValue(value, scale, innerHeight) {
  const span = Math.max(1, scale.max - scale.min)
  const ratio = (value - scale.min) / span
  return PAD.top + innerHeight - ratio * innerHeight
}

/**
 * X For Season.
 */
function xForSeason(season, minSeason, maxSeason, innerWidth) {
  if (minSeason === maxSeason) {
    return PAD.left + innerWidth / 2
  }
  return PAD.left + ((season - minSeason) / (maxSeason - minSeason)) * innerWidth
}

function seasonFromX(svgX, minSeason, maxSeason, innerWidth) {
  if (minSeason === maxSeason) {
    return minSeason
  }
  const t = (svgX - PAD.left) / Math.max(1, innerWidth)
  return minSeason + t * (maxSeason - minSeason)
}

function clampRange(min, max, fullMin, fullMax) {
  const fullSpan = fullMax - fullMin
  if (fullSpan <= 0) {
    return { min: fullMin, max: fullMax }
  }
  let span = Math.max(MIN_SPAN, max - min)
  span = Math.min(span, fullSpan)
  let nextMin = min
  let nextMax = min + span
  if (nextMin < fullMin) {
    nextMin = fullMin
    nextMax = fullMin + span
  }
  if (nextMax > fullMax) {
    nextMax = fullMax
    nextMin = fullMax - span
  }
  return { min: nextMin, max: nextMax }
}

/**
 * Build Line Path.
 */
function buildLinePath(points, skillKey, { minSeason, maxSeason, yScale }) {
  const { width: innerWidth, height: innerHeight } = innerBox()
  const usable = points.filter((row) => {
    const value = row[skillKey]
    return value !== null && value !== undefined && !Number.isNaN(Number(value))
  })
  if (!usable.length) {
    return ''
  }

  return usable
    .map((row, index) => {
      const x = xForSeason(row.season, minSeason, maxSeason, innerWidth)
      const y = yForValue(Number(row[skillKey]), yScale, innerHeight)
      return `${index === 0 ? 'M' : 'L'} ${x.toFixed(1)} ${y.toFixed(1)}`
    })
    .join(' ')
}

/**
 * Pick Season Ticks.
 */
function pickSeasonTicks(seasons, count = 8) {
  if (!seasons.length) {
    return []
  }
  if (seasons.length <= count) {
    return seasons
  }
  const ticks = []
  const step = (seasons.length - 1) / (count - 1)
  for (let i = 0; i < count; i += 1) {
    ticks.push(seasons[Math.round(i * step)])
  }
  return [...new Set(ticks)]
}

/**
 * React component: Skills Timeline Chart.
 */
function SkillsTimelineChart({ history = [], position, isTwoWay = false }) {
  const availableSeries = useMemo(() => seriesForPosition(position, isTwoWay), [position, isTwoWay])
  const [selected, setSelected] = useState(() => defaultSelection(position, isTwoWay))
  const [view, setView] = useState(null)
  const plotRef = useRef(null)
  const dragRef = useRef(null)

  const selectionKey = `${position}|${isTwoWay}`
  const [seenSelectionKey, setSeenSelectionKey] = useState(selectionKey)
  if (seenSelectionKey !== selectionKey) {
    setSeenSelectionKey(selectionKey)
    setSelected(defaultSelection(position, isTwoWay))
  }

  const chronological = useMemo(() => {
    return [...history]
      .filter((row) => row?.season != null)
      .sort((a, b) => a.season - b.season)
  }, [history])

  const fullRange = useMemo(() => {
    if (!chronological.length) {
      return null
    }
    const seasons = chronological.map((row) => row.season)
    return { min: Math.min(...seasons), max: Math.max(...seasons) }
  }, [chronological])

  const rangeKey = `${fullRange?.min ?? ''}|${fullRange?.max ?? ''}`
  const [seenRangeKey, setSeenRangeKey] = useState(rangeKey)
  if (seenRangeKey !== rangeKey) {
    setSeenRangeKey(rangeKey)
    setView(null)
  }

  const viewMin = view?.min ?? fullRange?.min
  const viewMax = view?.max ?? fullRange?.max
  const zoomed = Boolean(fullRange && view && (view.min !== fullRange.min || view.max !== fullRange.max))

  const chart = useMemo(() => {
    if (!chronological.length || viewMin == null || viewMax == null) {
      return null
    }

    const activeKeys = availableSeries.filter((key) => selected.has(key))
    const values = []
    for (const row of chronological) {
      for (const key of activeKeys) {
        const value = row[key]
        if (value !== null && value !== undefined && !Number.isNaN(Number(value))) {
          values.push(Number(value))
        }
      }
    }
    if (!values.length) {
      return { empty: true }
    }

    const minSeason = viewMin
    const maxSeason = viewMax
    const yScale = SKILL_Y_SCALE
    const { width: innerWidth, height: innerHeight } = innerBox()
    const visibleSeasons = chronological
      .map((row) => row.season)
      .filter((season) => season >= minSeason && season <= maxSeason)

    const series = activeKeys.map((key) => {
      const path = buildLinePath(chronological, key, { minSeason, maxSeason, yScale })
      const last = [...chronological].reverse().find((row) => {
        if (row.season < minSeason || row.season > maxSeason) {
          return false
        }
        const value = row[key]
        return value !== null && value !== undefined && !Number.isNaN(Number(value))
      })
      const endValue = last ? Number(last[key]) : null
      return {
        key,
        path,
        color: SERIES_COLORS[key] || 'var(--link)',
        endX: last ? xForSeason(last.season, minSeason, maxSeason, innerWidth) : null,
        endY: endValue != null ? yForValue(endValue, yScale, innerHeight) : null,
        endValue,
      }
    })

    return {
      yScale,
      minSeason,
      maxSeason,
      xTicks: pickSeasonTicks(visibleSeasons.length ? visibleSeasons : chronological.map((row) => row.season)),
      series,
      innerWidth,
      innerHeight,
    }
  }, [chronological, availableSeries, selected, viewMin, viewMax])

  function applyZoom(factor, anchorSeason) {
    if (!fullRange || viewMin == null || viewMax == null) {
      return
    }
    const span = Math.max(MIN_SPAN, viewMax - viewMin)
    const nextSpan = Math.max(MIN_SPAN, span * factor)
    const anchor =
      anchorSeason == null || !Number.isFinite(anchorSeason) ? (viewMin + viewMax) / 2 : anchorSeason
    const ratio = span === 0 ? 0.5 : (anchor - viewMin) / span
    const nextMin = anchor - nextSpan * ratio
    const nextMax = nextMin + nextSpan
    setView(clampRange(nextMin, nextMax, fullRange.min, fullRange.max))
  }

  function resetZoom() {
    setView(null)
  }

  useEffect(() => {
    const node = plotRef.current
    if (!node || !fullRange) {
      return undefined
    }
    const onWheel = (event) => {
      event.preventDefault()
      const rect = node.getBoundingClientRect()
      const svgX = ((event.clientX - rect.left) / Math.max(1, rect.width)) * CHART_WIDTH
      const inner = innerBox()
      const anchor = seasonFromX(svgX, viewMin, viewMax, inner.width)
      applyZoom(event.deltaY > 0 ? 1.18 : 1 / 1.18, anchor)
    }
    node.addEventListener('wheel', onWheel, { passive: false })
    return () => node.removeEventListener('wheel', onWheel)
  }, [fullRange, viewMin, viewMax])

  function onPointerDown(event) {
    if (!fullRange || viewMin == null || viewMax == null) {
      return
    }
    event.currentTarget.setPointerCapture(event.pointerId)
    dragRef.current = {
      startX: event.clientX,
      min: viewMin,
      max: viewMax,
    }
  }

  function onPointerMove(event) {
    const drag = dragRef.current
    if (!drag || !fullRange) {
      return
    }
    const rect = event.currentTarget.getBoundingClientRect()
    const inner = innerBox()
    const svgPerPx = CHART_WIDTH / Math.max(1, rect.width)
    const seasonPerSvg = (drag.max - drag.min) / Math.max(1, inner.width)
    const deltaSeasons = (event.clientX - drag.startX) * svgPerPx * seasonPerSvg
    setView(clampRange(drag.min - deltaSeasons, drag.max - deltaSeasons, fullRange.min, fullRange.max))
  }

  function onPointerUp(event) {
    if (dragRef.current) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
    dragRef.current = null
  }

  function toggleSeries(key) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(key)) {
        if (next.size === 1) {
          return prev
        }
        next.delete(key)
      } else {
        next.add(key)
      }
      return next
    })
  }

  if (!chronological.length) {
    return (
      <div className="flex h-[22rem] items-center justify-center border border-dashed border-rule-strong bg-paper-deep/40 text-xs text-ink-faint">
        No skills history available.
      </div>
    )
  }

  const yearLabel =
    viewMin != null && viewMax != null
      ? Math.round(viewMin) === Math.round(viewMax)
        ? String(Math.round(viewMin))
        : `${Math.round(viewMin)}–${Math.round(viewMax)}`
      : ''

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {availableSeries.map((key) => {
            const checked = selected.has(key)
            const color = SERIES_COLORS[key] || 'var(--link)'
            return (
              <label
                key={key}
                className="inline-flex cursor-pointer items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-muted"
              >
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggleSeries(key)}
                  className="h-3.5 w-3.5 rounded border-rule-strong bg-paper-raised text-link focus:ring-link/40"
                  style={{ accentColor: color }}
                />
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full" style={{ backgroundColor: color }} aria-hidden />
                  {skillLabel(key)}
                </span>
              </label>
            )
          })}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-muted">
            {yearLabel}
          </p>
          <button
            type="button"
            className="border border-rule bg-paper-raised px-2 py-1 text-[11px] font-semibold uppercase tracking-[0.16em] text-ink hover:border-rule-strong"
            onClick={() => applyZoom(1 / 1.35, (viewMin + viewMax) / 2)}
          >
            Zoom in
          </button>
          <button
            type="button"
            className="border border-rule bg-paper-raised px-2 py-1 text-[11px] font-semibold uppercase tracking-[0.16em] text-ink hover:border-rule-strong"
            onClick={() => applyZoom(1.35, (viewMin + viewMax) / 2)}
          >
            Zoom out
          </button>
          <button
            type="button"
            className="border border-rule bg-paper-raised px-2 py-1 text-[11px] font-semibold uppercase tracking-[0.16em] text-ink hover:border-rule-strong disabled:opacity-40"
            onClick={resetZoom}
            disabled={!zoomed}
          >
            Reset
          </button>
        </div>
      </div>

      {!chart || chart.empty ? (
        <div className="flex h-[22rem] items-center justify-center border border-dashed border-rule-strong bg-paper-deep/40 text-xs text-ink-faint">
          Select at least one skill with recorded grades.
        </div>
      ) : (
        <svg
          ref={plotRef}
          viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
          className="h-[22rem] w-full cursor-grab border border-rule bg-paper-deep touch-none active:cursor-grabbing md:h-[26rem]"
          role="img"
          aria-label="Career curve on a 20 to 80 scale. Scroll to zoom seasons, drag to pan."
          data-career-scale="20-80"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
        >
          <defs>
            <clipPath id="career-plot-clip">
              <rect
                x={PAD.left}
                y={PAD.top}
                width={chart.innerWidth}
                height={chart.innerHeight}
              />
            </clipPath>
          </defs>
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
                  fontSize="11"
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

          {chart.xTicks.map((season) => {
            const x = xForSeason(season, chart.minSeason, chart.maxSeason, chart.innerWidth)
            return (
              <text
                key={`x-${season}`}
                x={x}
                y={CHART_HEIGHT - PAD.bottom + 16}
                textAnchor="middle"
                fill="var(--ink-faint)"
                fontSize="11"
                className="tabular-nums"
              >
                {season}
              </text>
            )
          })}

          <text
            x={(PAD.left + CHART_WIDTH - PAD.right) / 2}
            y={CHART_HEIGHT - 8}
            textAnchor="middle"
            fill="var(--ink-muted)"
            fontSize="11"
            fontWeight="600"
          >
            Season
          </text>
          <text
            x={14}
            y={(PAD.top + CHART_HEIGHT - PAD.bottom) / 2}
            textAnchor="middle"
            fill="var(--ink-muted)"
            fontSize="11"
            fontWeight="600"
            transform={`rotate(-90 14 ${(PAD.top + CHART_HEIGHT - PAD.bottom) / 2})`}
          >
            20–80
          </text>

          <g clipPath="url(#career-plot-clip)">
            {chart.series.map((series) =>
              series.path ? (
                <g key={series.key}>
                  <path
                    d={series.path}
                    fill="none"
                    stroke={series.color}
                    strokeWidth="2.4"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                  {series.endX != null && series.endY != null ? (
                    <>
                      <circle cx={series.endX} cy={series.endY} r="3.5" fill={series.color} />
                      <text
                        x={series.endX + 6}
                        y={series.endY + 4}
                        fill={series.color}
                        fontSize="11"
                        fontWeight="600"
                        className="tabular-nums"
                      >
                        {Math.round(series.endValue)}
                      </text>
                    </>
                  ) : null}
                </g>
              ) : null,
            )}
          </g>
        </svg>
      )}
      <p className="text-xs text-ink-muted">Scroll to zoom seasons. Drag to pan. Grades stay on the 20–80 scale.</p>
    </div>
  )
}

export default SkillsTimelineChart
