/*
 * FILE GUIDE — ChartKit.jsx
 * What this is: Shared SVG/HTML primitives for the quiet "Elo / Rank" chart look (SIM-435).
 * What the user sees: Small uppercase chart header, horizontal gridlines (rule-strong, dark-readable)
 *   with left tick labels, dashed reference line, axis titles and an end-of-line value label.
 * API endpoints: None.
 */
import { CHART_FONT_SIZE } from '../lib/chartAxes.js'

/**
 * Compact uppercase title + faint subtitle above a chart.
 */
export function ChartHeader({ title, subtitle }) {
  return (
    <div>
      <p className="text-xs font-semibold uppercase tracking-[0.18em] text-ink-muted">{title}</p>
      {subtitle ? <p className="text-[11px] text-ink-faint">{subtitle}</p> : null}
    </div>
  )
}

/**
 * Light horizontal gridlines with left-axis tick labels (no vertical grid).
 */
export function HorizontalGrid({ ticks, yFor, width, pad, formatYTick }) {
  return ticks.map((tick) => {
    const y = yFor(tick)
    return (
      <g key={`grid-${tick}`}>
        <line
          x1={pad.left}
          y1={y}
          x2={width - pad.right}
          y2={y}
          stroke="var(--rule)"
          strokeWidth="1"
        />
        <text
          x={pad.left - 8}
          y={y + 3}
          textAnchor="end"
          fill="var(--ink-faint)"
          fontSize={CHART_FONT_SIZE}
          className="tabular-nums"
        >
          {formatYTick ? formatYTick(tick) : tick}
        </text>
      </g>
    )
  })
}

/**
 * Dashed horizontal reference line (e.g. 1500 baseline) with optional label.
 */
export function ReferenceLine({ y, width, pad, label }) {
  return (
    <g>
      <line
        x1={pad.left}
        y1={y}
        x2={width - pad.right}
        y2={y}
        stroke="var(--rule-strong)"
        strokeWidth="1"
        strokeDasharray="4 4"
      />
      {label ? (
        <text x={width - pad.right} y={y - 4} textAnchor="end" fill="var(--ink-faint)" fontSize="9">
          {label}
        </text>
      ) : null}
    </g>
  )
}

/**
 * Bottom + left axis lines (single left Y axis).
 */
export function AxisLines({ width, height, pad }) {
  return (
    <>
      <line
        x1={pad.left}
        y1={height - pad.bottom}
        x2={width - pad.right}
        y2={height - pad.bottom}
        stroke="var(--rule-strong)"
        strokeWidth="1"
      />
      <line
        x1={pad.left}
        y1={pad.top}
        x2={pad.left}
        y2={height - pad.bottom}
        stroke="var(--rule-strong)"
        strokeWidth="1"
      />
    </>
  )
}

/**
 * Bold-ish axis titles: X centered under the plot, Y rotated on the left edge.
 */
export function AxisTitles({ width, height, pad, xLabel, yLabel }) {
  const midY = (pad.top + height - pad.bottom) / 2
  return (
    <>
      <text
        x={(pad.left + width - pad.right) / 2}
        y={height - 4}
        textAnchor="middle"
        fill="var(--ink-muted)"
        fontSize={CHART_FONT_SIZE}
        fontWeight="600"
      >
        {xLabel}
      </text>
      <text
        x={12}
        y={midY}
        textAnchor="middle"
        fill="var(--ink-muted)"
        fontSize={CHART_FONT_SIZE}
        fontWeight="600"
        transform={`rotate(-90 12 ${midY})`}
      >
        {yLabel}
      </text>
    </>
  )
}

/**
 * Small value label placed just right of a line's end point.
 */
export function EndLabel({ x, y, color, children }) {
  return (
    <text x={x} y={y + 4} fill={color} fontSize={CHART_FONT_SIZE} fontWeight="600" className="tabular-nums">
      {children}
    </text>
  )
}
