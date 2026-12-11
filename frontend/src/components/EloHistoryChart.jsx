/*
 * FILE GUIDE — EloHistoryChart.jsx
 * What this is: Line chart of team Elo rating over time.
 * What the user sees: Elo trend on national team detail pages.
 * API endpoints: None; uses elo-history data
 */
// --- Section: Imports ---
import { useMemo } from 'react'

import { statusLabel } from '../lib/format.js'
import {
  CHART_EMPTY_CLASS,
  CHART_FRAME_CLASS,
  formatTick,
  niceScale,
  yForScale,
} from '../lib/chartAxes.js'
import { AxisLines, AxisTitles, ChartHeader, EndLabel, HorizontalGrid, ReferenceLine } from './ChartKit.jsx'

// --- Section: Constants ---
const CHART_WIDTH = 720
const CHART_HEIGHT = 320
const PAD = { top: 20, right: 48, bottom: 40, left: 52 }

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
function yForValue(value, scale, { innerHeight, higherIsBetter = true }) {
  return yForScale(value, scale, { top: PAD.top, innerHeight, higherIsBetter, minSpan: 1 })
}

/**
 * X For Index.
 */
function xForIndex(index, maxIndex, innerWidth) {
  if (maxIndex <= 1) {
    return PAD.left + innerWidth / 2
  }
  return PAD.left + ((index - 1) / (maxIndex - 1)) * innerWidth
}

/**
 * Build Line Path.
 */
function buildLinePath(points, { xValue, yValue, xMax, yScale, higherIsBetter = true }) {
  if (!points.length) {
    return ''
  }

  const { width: innerWidth, height: innerHeight } = innerBox()
  const resolvedMaxX = xMax || Math.max(...points.map(xValue), 1)

  return points
    .map((point, index) => {
      const x = xForIndex(xValue(point), resolvedMaxX, innerWidth)
      const y = yForValue(yValue(point), yScale, { innerHeight, higherIsBetter })
      return `${index === 0 ? 'M' : 'L'} ${x.toFixed(1)} ${y.toFixed(1)}`
    })
    .join(' ')
}

/**
 * Pick X Ticks.
 */
function pickXTicks(maxX, count = 5) {
  if (maxX <= 1) {
    return [1]
  }
  if (maxX <= count) {
    return Array.from({ length: maxX }, (_, index) => index + 1)
  }
  const step = Math.max(1, Math.round(maxX / (count - 1)))
  const ticks = []
  for (let value = 1; value <= maxX; value += step) {
    ticks.push(value)
  }
  if (ticks[ticks.length - 1] !== maxX) {
    ticks.push(maxX)
  }
  return ticks
}
/**
 * Shared domain from API global scale, falling back to this series' min/max.
 */
function resolveDomain(points, valueKey, scaleMin, scaleMax) {
  const localValues = points.map((point) => point[valueKey]).filter((value) => value != null)
  if (!localValues.length) {
    return null
  }
  const localMin = Math.min(...localValues)
  const localMax = Math.max(...localValues)
  const min = scaleMin != null ? Math.min(scaleMin, localMin) : localMin
  const max = scaleMax != null ? Math.max(scaleMax, localMax) : localMax
  return { min, max }
}

/**
 * React component: Axis Chart.
 */
function AxisChart({
  title,
  subtitle,
  path,
  points,
  yScale,
  xTicks,
  xMax,
  xValue,
  yValue,
  xAxisLabel,
  yAxisLabel,
  higherIsBetter = true,
  referenceLine,
  referenceLabel,
  formatYTick,
  formatXTick,
  stroke = 'var(--link)',
  emptyText,
}) {
  const { width: innerWidth, height: innerHeight } = innerBox()

  if (!path || !points.length) {
    return (
      <div className="min-w-0 w-full space-y-2">
        <ChartHeader title={title} subtitle={subtitle} />
        <div className={CHART_EMPTY_CLASS}>
          {emptyText}
        </div>
      </div>
    )
  }

  const lastPoint = points[points.length - 1]
  const endX = xForIndex(xValue(lastPoint), xMax, innerWidth)
  const endY = yForValue(yValue(lastPoint), yScale, { innerHeight, higherIsBetter })

  return (
    <div className="min-w-0 w-full space-y-2">
      <ChartHeader title={title} subtitle={subtitle} />
      <svg
        viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
        className={CHART_FRAME_CLASS}
        role="img"
        aria-label={`${title} chart`}
      >
        <HorizontalGrid
          ticks={yScale.ticks}
          yFor={(value) => yForValue(value, yScale, { innerHeight, higherIsBetter })}
          width={CHART_WIDTH}
          pad={PAD}
          formatYTick={formatYTick}
        />

        {referenceLine != null && referenceLine >= yScale.min && referenceLine <= yScale.max ? (
          <ReferenceLine
            y={yForValue(referenceLine, yScale, { innerHeight, higherIsBetter })}
            width={CHART_WIDTH}
            pad={PAD}
            label={referenceLabel}
          />
        ) : null}

        <AxisLines width={CHART_WIDTH} height={CHART_HEIGHT} pad={PAD} />

        {xTicks.map((tick) => {
          const x = xForIndex(typeof tick === 'object' ? tick.value : tick, xMax, innerWidth)
          return (
            <text
              key={`x-${typeof tick === 'object' ? tick.value : tick}`}
              x={x}
              y={CHART_HEIGHT - PAD.bottom + 14}
              textAnchor="middle"
              fill="var(--ink-faint)"
              fontSize="10"
              className="tabular-nums"
            >
              {formatXTick ? formatXTick(tick) : tick}
            </text>
          )
        })}

        <AxisTitles
          width={CHART_WIDTH}
          height={CHART_HEIGHT}
          pad={PAD}
          xLabel={xAxisLabel}
          yLabel={yAxisLabel}
        />

        <path d={path} fill="none" stroke={stroke} strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" />
        <circle cx={endX} cy={endY} r="3.5" fill={stroke} />
        <EndLabel x={endX + 6} y={endY} color={stroke}>
          {formatYTick ? formatYTick(yValue(lastPoint)) : yValue(lastPoint)}
        </EndLabel>
      </svg>
    </div>
  )
}

/**
 * React component: Elo History Chart.
 */
function EloHistoryChart({ history }) {
  const rawEloPoints = history?.elo_points || history?.points || []
  const rankPoints = history?.rank_points || []
  const stats = history?.summary || {}
  const scale = history?.scale || {}
  const eloPoints = useMemo(
    () =>
      rawEloPoints.map((point, index) => ({
        ...point,
        // Older saves/API payloads used a global event number. Their position in
        // this already chronological team series is the deterministic game number.
        team_game_number: point.team_game_number ?? index + 1,
      })),
    [rawEloPoints],
  )

  const eloChart = useMemo(() => {
    if (!eloPoints.length) {
      return null
    }
    const domain = resolveDomain(eloPoints, 'elo_rating', scale.elo_min, scale.elo_max)
    if (!domain) {
      return null
    }
    const yScale = niceScale(domain.min, domain.max, 5)
    const xMax = Math.max(...eloPoints.map((point) => point.team_game_number), 1)
    return {
      yScale,
      xMax,
      path: buildLinePath(eloPoints, {
        xValue: (point) => point.team_game_number,
        yValue: (point) => point.elo_rating,
        xMax,
        yScale,
        higherIsBetter: true,
      }),
      xTicks: pickXTicks(xMax),
    }
  }, [eloPoints, scale.elo_min, scale.elo_max])

  const rankChart = useMemo(() => {
    if (!rankPoints.length) {
      return null
    }
    const domain = resolveDomain(rankPoints, 'elo_rank', scale.rank_min, scale.rank_max)
    if (!domain) {
      return null
    }
    const yScale = niceScale(domain.min, domain.max, 5)
    const xMax = rankPoints.length
    return {
      yScale,
      xMax,
      path: buildLinePath(rankPoints, {
        xValue: (point) => point.phase_index,
        yValue: (point) => point.elo_rank,
        xMax,
        yScale,
        higherIsBetter: false,
      }),
      xTicks: (rankPoints.length > 6
        ? rankPoints.filter((_, index) => index === 0 || index === rankPoints.length - 1 || index % 2 === 0)
        : rankPoints
      ).map((point) => ({
        value: point.phase_index,
        // SIM-451: yearly offseason rankings — label by season year.
        label:
          point.season != null
            ? String(point.season)
            : statusLabel(point.phase).replace('Preseason / ', ''),
      })),
    }
  }, [rankPoints, scale.rank_min, scale.rank_max])

  if (!eloPoints.length && !rankPoints.length) {
    return (
      <div className={CHART_EMPTY_CLASS}>
        No ranked international games yet
      </div>
    )
  }

  const eloRange =
    stats.min_rating != null && stats.max_rating != null
      ? `${Math.round(stats.min_rating)}–${Math.round(stats.max_rating)} over ${eloPoints.length} games`
      : `${eloPoints.length} rated games`

  return (
    <div className="grid gap-6 md:grid-cols-2">
      <AxisChart
        title="Elo Rating"
        subtitle={`Updated after every international game · ${eloRange} · Y-axis shared across all nations`}
        path={eloChart?.path}
        points={eloPoints}
        yScale={eloChart?.yScale || { min: 0, max: 1, ticks: [0, 1] }}
        xTicks={eloChart?.xTicks || [1]}
        xMax={eloChart?.xMax || 1}
        xValue={(point) => point.team_game_number}
        yValue={(point) => point.elo_rating}
        xAxisLabel="International game #"
        yAxisLabel="Elo rating"
        higherIsBetter
        referenceLine={1500}
        referenceLabel="1500 baseline"
        formatYTick={(value) => formatTick(value)}
        emptyText="No Elo games yet"
      />
      <AxisChart
        title="Global Rank"
        subtitle="Lower rank is better · yearly offseason rankings · Y-axis shared across all nations"
        path={rankChart?.path}
        points={rankPoints}
        yScale={rankChart?.yScale || { min: 1, max: 2, ticks: [1, 2] }}
        xTicks={rankChart?.xTicks || []}
        xMax={rankChart?.xMax || 1}
        xValue={(point) => point.phase_index}
        yValue={(point) => point.elo_rank}
        xAxisLabel="Season"
        yAxisLabel="Global rank"
        higherIsBetter={false}
        stroke="var(--accent)"
        formatYTick={(value) => formatTick(value, { prefix: '#' })}
        formatXTick={(tick) => (typeof tick === 'object' ? tick.label : tick)}
        emptyText="No yearly rank snapshots yet"
      />
    </div>
  )
}

export default EloHistoryChart
