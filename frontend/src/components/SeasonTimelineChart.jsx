/*
 * FILE GUIDE — SeasonTimelineChart.jsx
 * What this is: Season-by-season performance timeline v2 (SIM-343).
 * What the user sees: Mode tabs (League GB, Playoffs, GAC, Tournaments, XII)
 *   with connected line(s) in the quiet Elo / Rank chart style (SIM-435): one left Y axis,
 *   horizontal grid + vertical season separators (SIM-473), thin lines, small dots, team logo
 *   + value at each line's end and on hover; leader seasons get a ring. League Detail overlays
 *   all clubs with hover-focus and density filters.
 * API endpoints: None; parent loads GET /api/teams/:id/timeline,
 *   GET /api/leagues/:id/timeline, or GET /api/tournaments/:id/timeline.
 */
import { useMemo, useState } from 'react'

import LogoBadge from './LogoBadge.jsx'
import { TeamNameText } from './TeamMark.jsx'
import {
  computeJitterOffsets,
  contiguousSegments,
  isContinuousTimelineMode,
  jitterDyFor,
  jitterDxFor,
  timelineModeMetric,
  defaultTimelineMode,
  filterTimelineByTopN,
  formatTimelineTick,
  isLeaderPoint,
  modeHasPoints,
  normalizeModeSeries,
  pickSeasonTicks,
  resolveTimelineTopN,
  scaleForMode,
  seriesLedAtLeastOnce,
  sortSeriesForDraw,
  timelineMarkerSize,
  timelineSeriesKey,
} from '../lib/seasonTimeline.js'
import { getBrandColors, pickLogoPath, resolveAssetUrl, teamName } from '../lib/format.js'
import { CHART_EMPTY_CLASS, CHART_FRAME_CLASS, CHART_LINE_WIDTH, yForScale } from '../lib/chartAxes.js'
import { AxisLines, AxisTitles, ChartHeader, EndLabel, HorizontalGrid, ReferenceLine } from './ChartKit.jsx'

const CHART_WIDTH = 880
const CHART_HEIGHT = 380
// Right padding: end logo (+dxEnd jitter) + value label must stay inside the viewBox (SIM-530).
const PAD = { top: 24, right: 112, bottom: 44, left: 52 }

function innerBox() {
  return {
    width: CHART_WIDTH - PAD.left - PAD.right,
    height: CHART_HEIGHT - PAD.top - PAD.bottom,
  }
}

function xForSeason(season, minSeason, maxSeason, innerWidth) {
  if (minSeason === maxSeason) {
    return PAD.left + innerWidth / 2
  }
  return PAD.left + ((season - minSeason) / (maxSeason - minSeason)) * innerWidth
}

function yForValue(value, scale, innerHeight, higherIsBetter) {
  return yForScale(value, scale, { top: PAD.top, innerHeight, higherIsBetter })
}

/**
 * Short end-of-line value text, e.g. 'GB 2.5', '3rd', 'II'.
 */
function endValueLabel(value, mode) {
  const text = formatTimelineTick(value, mode)
  return mode?.y_metric === 'games_back' ? `GB ${text}` : text
}

/**
 * Dashed reference value per metric: leader (0 GB), champion (1st), top tier (I).
 */
function referenceForMode(mode) {
  if (mode?.y_metric === 'games_back') return { value: 0, label: 'Leader' }
  if (mode?.y_metric === 'tier') return { value: 1, label: 'Top tier' }
  return { value: 1, label: 'Champion' }
}

/**
 * Elo-style subtitle under the chart header (replaces the old footnote).
 */
const JITTER_NOTE = ' · overlapping clubs are offset slightly so each stays visible'

function subtitleForMode(mode, multi, jittered = false) {
  const note = multi && jittered ? JITTER_NOTE : ''
  if (mode?.y_metric === 'games_back') {
    return multi
      ? `Games back from the league leader each season (0 at the top) · hover a line to isolate a club · All clubs / Leaders only manage density${note}`
      : 'Games back from the division/league leader each season (0 at the top)'
  }
  if (mode?.y_metric === 'tier') {
    return multi
      ? `Table tier played each season (I at the top) · hover a club to isolate its path${note}`
      : 'Table tier played each season (Tables I at the top)'
  }
  const continuous = isContinuousTimelineMode(mode)
  const gapText = continuous
    ? 'appearances connected across skipped years'
    : 'gaps mark missing years'
  return multi
    ? `Event placement each season (champion at the top) · ${gapText} · hover to isolate a club${note}`
    : `Event placement each season (champion at the top) · ${gapText}`
}

/**
 * Small default marker: filled dot, optional leader ring.
 */
function DotMarker({ point, color, team, r, leader, dimmed }) {
  const abbr = (team?.abbreviation || '?').slice(0, 3)
  return (
    <g
      transform={`translate(${point.x}, ${point.y})`}
      opacity={dimmed ? 0.18 : 1}
      style={{ transition: 'opacity 120ms ease' }}
    >
      <title>{`${teamName(team) || abbr} · ${point.season}: ${point.label || point.value}`}</title>
      {leader ? (
        <circle cx={0} cy={0} r={r + 3} fill="none" stroke={color} strokeWidth="1.25" strokeOpacity="0.55" />
      ) : null}
      <circle cx={0} cy={0} r={r} fill={color} stroke="var(--paper-deep)" strokeWidth="1" />
    </g>
  )
}

function buildSegmentPath(segment, { minSeason, maxSeason, yScale, higherIsBetter, dyForSeason }) {
  const { width: innerWidth, height: innerHeight } = innerBox()
  return segment
    .map((point, index) => {
      const x = xForSeason(point.season, minSeason, maxSeason, innerWidth)
      // Jitter is visual only: same offset as the markers so path and dots stay aligned.
      const y = yForValue(point.value, yScale, innerHeight, higherIsBetter) + (dyForSeason?.(point.season) ?? 0)
      return `${index === 0 ? 'M' : 'L'} ${x.toFixed(1)} ${y.toFixed(1)}`
    })
    .join(' ')
}

function teamsLookup(timeline) {
  const map = {}
  for (const team of timeline?.teams || []) {
    if (team?.id != null) map[team.id] = team
  }
  if (timeline?.team?.id != null) {
    map[timeline.team.id] = timeline.team
  }
  return map
}

/**
 * Logo marker at a chart point; falls back to a branded disc + abbr.
 * Prefers compact logo variants (small/insig) for density.
 */
function SeriesMarker({ point, color, team, size, leader, focused, dimmed }) {
  const logoPath = pickLogoPath(team, 'xs') || pickLogoPath(team, 'header')
  const logoUrl = resolveAssetUrl(logoPath)
  const half = size / 2
  const abbr = (team?.abbreviation || '?').slice(0, 3)
  const colors = getBrandColors(team)
  const clipId = `tl-clip-${point.season}-${team?.id ?? 'x'}-${String(color).replace(/[^a-zA-Z0-9]/g, '')}`
  const strokeW = leader || focused ? 2.4 : 1.6
  const ring = leader ? half + 2.5 : half

  return (
    <g
      transform={`translate(${point.x}, ${point.y})`}
      opacity={dimmed ? 0.18 : 1}
      style={{ transition: 'opacity 120ms ease' }}
    >
      <title>
        {`${teamName(team) || abbr} · ${point.season}: ${point.label || point.value}`}
      </title>
      {leader ? (
        <circle
          cx={0}
          cy={0}
          r={ring}
          fill="none"
          stroke={color}
          strokeWidth="1.25"
          strokeOpacity="0.55"
        />
      ) : null}
      {logoUrl ? (
        <>
          <defs>
            <clipPath id={clipId}>
              <circle cx={0} cy={0} r={half - 1.5} />
            </clipPath>
          </defs>
          <circle
            cx={0}
            cy={0}
            r={half}
            fill="var(--paper-raised)"
            stroke={color}
            strokeWidth={strokeW}
          />
          <image
            href={logoUrl}
            x={-half + 2.5}
            y={-half + 2.5}
            width={size - 5}
            height={size - 5}
            clipPath={`url(#${clipId})`}
            preserveAspectRatio="xMidYMid meet"
          />
        </>
      ) : (
        <>
          <circle
            cx={0}
            cy={0}
            r={half - 0.5}
            fill={colors.primary || color}
            stroke="var(--paper-raised)"
            strokeWidth={strokeW}
          />
          <text
            x={0}
            y={3.5}
            textAnchor="middle"
            fill="var(--ink)"
            fontSize={size >= 20 ? 9 : 7.5}
            fontWeight="800"
            className="uppercase"
            style={{ letterSpacing: '0.02em' }}
          >
            {abbr}
          </text>
        </>
      )}
    </g>
  )
}

/**
 * Floating detail card for the hovered season / club.
 */
function HoverCard({ tip, mode }) {
  if (!tip) return null
  return (
    <div
      className="pointer-events-none absolute z-10 min-w-[10rem] border border-rule-strong bg-paper-raised px-3 py-2 shadow-md"
      style={{ left: tip.clientX, top: tip.clientY, transform: 'translate(12px, 12px)' }}
    >
      <div className="flex items-center gap-2">
        <LogoBadge entity={tip.team} size="xs" shape="rounded-lg" />
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-ink">
            {tip.team?.abbreviation || teamName(tip.team) || 'Club'}
          </p>
          <p className="text-xs text-ink-muted">
            {tip.season}
            {tip.label ? ` · ${tip.label}` : ` · ${formatTimelineTick(tip.value, mode)}`}
          </p>
        </div>
      </div>
    </div>
  )
}

/**
 * Season performance timeline with mode tabs and optional multi-team overlay.
 * Tournament finishes timelines may include allowed_top_n / default_top_n (SIM-433).
 */
function SeasonTimelineChart({ timeline, loading = false, error = null, onRetry }) {
  const allowedTopN = useMemo(
    () =>
      [...(timeline?.allowed_top_n || [])]
        .map((value) => Number(value))
        .filter((value) => Number.isFinite(value) && value >= 1)
        .sort((left, right) => left - right),
    [timeline?.allowed_top_n],
  )
  const showTopN = allowedTopN.length > 0
  const timelineTopNKey = `${timeline?.tournament_id ?? ''}|${timeline?.default_top_n ?? ''}|${(timeline?.allowed_top_n || []).join(',')}`
  const resolvedTopN = resolveTimelineTopN(timeline)
  const [topN, setTopN] = useState(resolvedTopN)
  const [seenTopNKey, setSeenTopNKey] = useState(timelineTopNKey)
  if (seenTopNKey !== timelineTopNKey) {
    setSeenTopNKey(timelineTopNKey)
    setTopN(resolvedTopN)
  }

  const filteredTimeline = useMemo(
    () => (showTopN ? filterTimelineByTopN(timeline, topN) : timeline),
    [timeline, showTopN, topN],
  )

  const modes = useMemo(() => filteredTimeline?.modes || [], [filteredTimeline?.modes])
  const teamsById = useMemo(() => teamsLookup(filteredTimeline), [filteredTimeline])
  const [modeKey, setModeKey] = useState(null)
  const [hiddenIds, setHiddenIds] = useState(() => new Set())
  const [focusKey, setFocusKey] = useState(null)
  const [hoverTip, setHoverTip] = useState(null)

  const preferredMode = modes.length
    ? filteredTimeline?.default_mode || defaultTimelineMode(modes)
    : null
  const modeStillValid = modes.some((mode) => mode.key === modeKey && modeHasPoints(mode))
  const nextModeKey = modes.length ? (modeStillValid ? modeKey : preferredMode) : null
  if (nextModeKey !== modeKey) {
    setModeKey(nextModeKey)
  }

  const seriesResetKey = `${timeline?.league_id ?? ''}|${timeline?.team_id ?? ''}|${timeline?.tournament_id ?? ''}|${modeKey ?? ''}|${topN ?? ''}`
  const [seenSeriesResetKey, setSeenSeriesResetKey] = useState(seriesResetKey)
  if (seenSeriesResetKey !== seriesResetKey) {
    setSeenSeriesResetKey(seriesResetKey)
    setHiddenIds(new Set())
    setFocusKey(null)
    setHoverTip(null)
  }

  const activeMode = useMemo(
    () => modes.find((mode) => mode.key === modeKey) || modes.find((mode) => modeHasPoints(mode)) || modes[0],
    [modes, modeKey],
  )

  const allSeries = useMemo(
    () => normalizeModeSeries(activeMode, teamsById),
    [activeMode, teamsById],
  )

  const visibleSeries = useMemo(
    () => allSeries.filter((entry) => !hiddenIds.has(timelineSeriesKey(entry))),
    [allSeries, hiddenIds],
  )

  const drawSeries = useMemo(
    () => sortSeriesForDraw(visibleSeries, focusKey),
    [visibleSeries, focusKey],
  )

  const multi = allSeries.length > 1
  const leadersAvailable = useMemo(
    () => allSeries.some((entry) => seriesLedAtLeastOnce(entry, activeMode)),
    [allSeries, activeMode],
  )

  const chart = useMemo(() => {
    if (!activeMode) return null
    const points = visibleSeries.flatMap((entry) => entry.points)
    if (!points.length) {
      return { empty: true }
    }
    const seasons = [...new Set(points.map((point) => point.season))].sort((a, b) => a - b)
    const minSeason = Math.min(...seasons)
    const maxSeason = Math.max(...seasons)
    const yScale = scaleForMode(activeMode, points)
    if (activeMode.y_min != null) {
      yScale.min = Math.min(yScale.min, activeMode.y_min)
    }
    if (activeMode.y_max != null) {
      yScale.max = Math.max(yScale.max, activeMode.y_max)
    }
    const higherIsBetter = Boolean(activeMode.higher_is_better)
    const { width: innerWidth, height: innerHeight } = innerBox()
    const markerSize = timelineMarkerSize({
      multi,
      pointCount: points.length,
      seasonSpan: maxSeason - minSeason,
    })

    // SIM-435: deterministic lane offsets (stable legend order, visible series only).
    // Single-team views and one-visible-club overlays get all-zero offsets.
    const jitter = computeJitterOffsets(visibleSeries, {
      yScale,
      innerHeight,
      metric: timelineModeMetric(activeMode),
      multi,
      singleSeason: minSeason === maxSeason,
    })

    const drawn = drawSeries.map((entry) => {
      const key = timelineSeriesKey(entry)
      const dyForSeason = (season) => jitterDyFor(jitter, key, season)
      const dxForSeason = (season) => jitterDxFor(jitter, key, season)
      // National events (e.g. Copa America) arrive under `tournaments`; connect
      // real appearances across skipped seasons while league/XII stay gapped.
      const continuousPath = isContinuousTimelineMode(activeMode)
      const segments = contiguousSegments(entry.points, {
        breakOnSeasonGaps: !continuousPath,
      })
      const paths = segments
        .map((segment) =>
          buildSegmentPath(segment, { minSeason, maxSeason, yScale, higherIsBetter, dyForSeason }),
        )
        .filter(Boolean)
      const markers = entry.points.map((point) => ({
        ...point,
        x: xForSeason(point.season, minSeason, maxSeason, innerWidth) + dxForSeason(point.season),
        // y is the jittered draw position; point.value stays the true value for tooltips.
        y: yForValue(point.value, yScale, innerHeight, higherIsBetter) + dyForSeason(point.season),
        leader: isLeaderPoint(point, activeMode),
      }))
      const lastMarker = markers[markers.length - 1] || null
      return { ...entry, paths, markers, lastMarker, dxEnd: jitter.dxEnd.get(key) ?? 0 }
    })

    return {
      empty: false,
      jittered: jitter.active,
      yScale,
      minSeason,
      maxSeason,
      higherIsBetter,
      innerWidth,
      innerHeight,
      drawn,
      markerSize,
      // SIM-473: vertical season separators (removed in SIM-435 Elo restyle).
      seasonGrid: seasons.length <= 24 ? seasons : pickSeasonTicks(minSeason, maxSeason, 12),
      xTicks: pickSeasonTicks(minSeason, maxSeason, multi ? 10 : 8),
      referenceY: (() => {
        const ref = referenceForMode(activeMode)
        if (ref.value < yScale.min || ref.value > yScale.max) return null
        return { y: yForValue(ref.value, yScale, innerHeight, higherIsBetter), label: ref.label }
      })(),
    }
  }, [activeMode, visibleSeries, drawSeries, multi])

  function toggleSeries(key) {
    setHiddenIds((prev) => {
      const next = new Set(prev)
      if (next.has(key)) {
        next.delete(key)
      } else {
        if (allSeries.length - next.size <= 1) return prev
        next.add(key)
      }
      return next
    })
  }

  function showAll() {
    setHiddenIds(new Set())
  }

  function showLeadersOnly() {
    const keep = new Set(
      allSeries
        .filter((entry) => seriesLedAtLeastOnce(entry, activeMode))
        .map((entry) => timelineSeriesKey(entry)),
    )
    if (!keep.size) {
      showAll()
      return
    }
    const next = new Set()
    for (const entry of allSeries) {
      const key = timelineSeriesKey(entry)
      if (!keep.has(key)) next.add(key)
    }
    // Always leave at least one series.
    if (next.size >= allSeries.length) return
    setHiddenIds(next)
  }

  function onMarkerEnter(event, entry, point) {
    const key = timelineSeriesKey(entry)
    setFocusKey(key)
    const host = event.currentTarget.ownerSVGElement?.parentElement
    if (!host) {
      setHoverTip({
        seriesKey: key,
        team: entry.team,
        season: point.season,
        value: point.value,
        label: point.label,
        clientX: 0,
        clientY: 0,
      })
      return
    }
    const rect = host.getBoundingClientRect()
    setHoverTip({
      seriesKey: key,
      team: entry.team,
      season: point.season,
      value: point.value,
      label: point.label,
      clientX: event.clientX - rect.left,
      clientY: event.clientY - rect.top,
    })
  }

  function clearHover() {
    setFocusKey(null)
    setHoverTip(null)
  }

  if (loading && !timeline) {
    return (
      <div className="flex h-[22rem] items-center justify-center border border-dashed border-rule-strong bg-paper-deep/40 text-xs text-ink-faint">
        Loading timeline…
      </div>
    )
  }

  if (error && !timeline) {
    return (
      <div className="flex h-[22rem] flex-col items-center justify-center gap-3 border border-dashed border-rule-strong bg-paper-deep/40 text-xs text-ink-faint">
        <p>Could not load timeline.</p>
        {onRetry ? (
          <button
            type="button"
            className="border border-rule bg-paper-raised px-3 py-1.5 text-[11px] font-semibold uppercase tracking-[0.16em] text-ink hover:border-rule-strong"
            onClick={onRetry}
          >
            Retry
          </button>
        ) : null}
      </div>
    )
  }

  if (!modes.length) {
    return (
      <div className="flex h-[22rem] items-center justify-center border border-dashed border-rule-strong bg-paper-deep/40 text-xs text-ink-faint">
        No timeline data yet.
      </div>
    )
  }

  const modeButtons = modes.filter((mode) => modeHasPoints(mode))
  const showModes = modeButtons.length ? modeButtons : modes
  const hideModeTabs = showModes.length <= 1 && showTopN
  const visibleCount = visibleSeries.length

  return (
    // min-w-0: SVG intrinsic width must not expand past the main column (SIM-530 UAT).
    <div className="relative min-w-0 w-full space-y-3">
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {hideModeTabs ? null : (
            showModes.map((mode) => {
              const active = mode.key === activeMode?.key
              const disabled = !modeHasPoints(mode)
              return (
                <button
                  key={mode.key}
                  type="button"
                  disabled={disabled}
                  onClick={() => setModeKey(mode.key)}
                  className={
                    active
                      ? 'border border-ink bg-ink px-3 py-1.5 text-[11px] font-semibold uppercase tracking-[0.16em] text-paper'
                      : 'border border-rule bg-paper-raised px-3 py-1.5 text-[11px] font-semibold uppercase tracking-[0.16em] text-ink hover:border-rule-strong disabled:opacity-40'
                  }
                >
                  {mode.label}
                </button>
              )
            })
          )}
          {showTopN ? (
            <label className="inline-flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-muted">
              Top
              <select
                value={topN}
                onChange={(event) => setTopN(Number(event.target.value))}
                className="border border-rule bg-paper-raised px-2 py-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-ink hover:border-rule-strong"
                aria-label="Top N finishes depth"
              >
                {allowedTopN.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
        {multi ? (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={showAll}
              className="border border-rule bg-paper-raised px-2.5 py-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-ink hover:border-rule-strong"
            >
              All clubs
            </button>
            {leadersAvailable ? (
              <button
                type="button"
                onClick={showLeadersOnly}
                className="border border-rule bg-paper-raised px-2.5 py-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-ink hover:border-rule-strong"
              >
                Leaders only
              </button>
            ) : null}
            <span className="self-center text-[10px] uppercase tracking-[0.14em] text-ink-faint">
              {visibleCount}/{allSeries.length} shown
            </span>
          </div>
        ) : null}
      </div>

      {multi && allSeries.length ? (
        <div className="flex max-h-28 min-w-0 flex-wrap gap-1.5 overflow-y-auto pr-1" onMouseLeave={clearHover}>
          {allSeries.map((entry) => {
            const key = timelineSeriesKey(entry)
            const hidden = hiddenIds.has(key)
            const focused = focusKey === key
            const label = entry.team?.abbreviation || teamName(entry.team) || `Team ${entry.teamId}`
            return (
              <button
                key={key}
                type="button"
                onClick={() => toggleSeries(key)}
                onMouseEnter={() => {
                  if (!hidden) setFocusKey(key)
                }}
                className={`inline-flex items-center gap-1.5 border px-1.5 py-1 text-[10px] font-semibold uppercase tracking-[0.1em] transition ${
                  hidden
                    ? 'border-rule bg-paper-deep/40 text-ink-faint opacity-45'
                    : focused
                      ? 'border-ink bg-paper-deep text-ink'
                      : 'border-rule-strong bg-paper-raised text-ink'
                }`}
                title={teamName(entry.team) || label}
                aria-pressed={!hidden}
              >
                <LogoBadge entity={entry.team} size="xs" shape="rounded-lg" />
                {entry.team?.abbreviation ? (
                  <span>{label}</span>
                ) : (
                  <TeamNameText team={entry.team} nameClassName="" />
                )}
              </button>
            )
          })}
        </div>
      ) : null}

      {!chart || chart.empty ? (
        <div className={`${CHART_EMPTY_CLASS} h-[22rem] aspect-auto`}>
          No seasons recorded for {activeMode?.label || 'this mode'} yet.
        </div>
      ) : (
        <div className="min-w-0 space-y-2">
          <ChartHeader title={`${activeMode.label} by season`} subtitle={subtitleForMode(activeMode, multi, chart.jittered)} />
          {/* overflow-x-auto: residual wide frames scroll inside the panel, not the viewport (SIM-530). */}
          <div className="relative min-w-0 overflow-x-auto" onMouseLeave={clearHover}>
            <HoverCard tip={hoverTip} mode={activeMode} />
            <svg
              viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
              className={`${CHART_FRAME_CLASS} min-w-0 max-w-full`}
              role="img"
              aria-label={`${activeMode.label} timeline by season`}
            >
              <HorizontalGrid
                ticks={chart.yScale.ticks}
                yFor={(value) => yForValue(value, chart.yScale, chart.innerHeight, chart.higherIsBetter)}
                width={CHART_WIDTH}
                pad={PAD}
                formatYTick={(value) => formatTimelineTick(value, activeMode)}
              />

              {/* SIM-473: vertical season separators (dropped by SIM-435 Elo restyle). */}
              {(chart.seasonGrid || []).map((season) => {
                const x = xForSeason(season, chart.minSeason, chart.maxSeason, chart.innerWidth)
                return (
                  <line
                    key={`vg-${season}`}
                    x1={x}
                    y1={PAD.top}
                    x2={x}
                    y2={CHART_HEIGHT - PAD.bottom}
                    stroke="var(--ink-faint)"
                    strokeWidth="1"
                    strokeOpacity="0.45"
                  />
                )
              })}

              {chart.referenceY ? (
                <ReferenceLine y={chart.referenceY.y} width={CHART_WIDTH} pad={PAD} label={chart.referenceY.label} />
              ) : null}

              <AxisLines width={CHART_WIDTH} height={CHART_HEIGHT} pad={PAD} />

              {chart.xTicks.map((season) => {
                const x = xForSeason(season, chart.minSeason, chart.maxSeason, chart.innerWidth)
                return (
                  <text
                    key={`x-${season}`}
                    x={x}
                    y={CHART_HEIGHT - PAD.bottom + 14}
                    textAnchor="middle"
                    fill="var(--ink-faint)"
                    fontSize="10"
                    className="tabular-nums"
                  >
                    {season}
                  </text>
                )
              })}

              <AxisTitles
                width={CHART_WIDTH}
                height={CHART_HEIGHT}
                pad={PAD}
                xLabel="Season"
                yLabel={activeMode.y_label}
              />

              {chart.drawn.map((entry) => {
                const key = timelineSeriesKey(entry)
                const dimmed = focusKey != null && focusKey !== key
                const focused = focusKey === key
                return entry.paths.map((path, index) => (
                  <g key={`seg-${key}-${index}`}>
                    <path
                      d={path}
                      fill="none"
                      stroke="transparent"
                      strokeWidth="14"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      onMouseEnter={() => setFocusKey(key)}
                      style={{ cursor: 'pointer' }}
                    />
                    <path
                      d={path}
                      fill="none"
                      stroke={entry.color}
                      strokeWidth={focused ? CHART_LINE_WIDTH + 0.5 : multi ? 1.75 : CHART_LINE_WIDTH}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      opacity={dimmed ? 0.14 : 1}
                      style={{ transition: 'opacity 120ms ease' }}
                    />
                  </g>
                ))
              })}

              {chart.drawn.map((entry) => {
                const key = timelineSeriesKey(entry)
                const dimmed = focusKey != null && focusKey !== key
                const focused = focusKey === key
                // P3: lighter dots in dense overlays (> 8 clubs).
                const dotR = focused ? 3.5 : multi ? (chart.drawn.length > 8 ? 2 : 2.5) : 3
                return entry.markers.map((markerPoint) => {
                  const isEnd = entry.lastMarker === markerPoint
                  // J3: tiny x stagger for end logos only; lines/dots keep season x.
                  const point =
                    isEnd && entry.dxEnd && chart.minSeason !== chart.maxSeason
                      ? { ...markerPoint, x: markerPoint.x + entry.dxEnd }
                      : markerPoint
                  const hoveredPoint =
                    hoverTip?.seriesKey === key && hoverTip?.season === point.season
                  // Logos only at the line end and on the hovered point; everything else is a dot.
                  const showLogo = isEnd || hoveredPoint
                  const logoSize = hoveredPoint ? chart.markerSize + 4 : chart.markerSize
                  return (
                    <g
                      key={`pt-${key}-${point.season}`}
                      onMouseEnter={(event) => onMarkerEnter(event, entry, point)}
                      onMouseLeave={() => setHoverTip(null)}
                      style={{ cursor: 'pointer' }}
                    >
                      <circle cx={point.x} cy={point.y} r="8" fill="transparent" />
                      {showLogo ? (
                        <SeriesMarker
                          point={point}
                          color={entry.color}
                          team={entry.team}
                          size={logoSize}
                          leader={point.leader}
                          focused={focused}
                          dimmed={dimmed}
                        />
                      ) : (
                        <DotMarker
                          point={point}
                          color={entry.color}
                          team={entry.team}
                          r={dotR}
                          leader={point.leader}
                          dimmed={dimmed}
                        />
                      )}
                    </g>
                  )
                })
              })}

              {chart.drawn.map((entry) => {
                const key = timelineSeriesKey(entry)
                const last = entry.lastMarker
                if (!last) return null
                // Many overlaid clubs would collide: label only focused (or few) series.
                const labelled = !multi || focusKey === key || chart.drawn.length <= 6
                if (!labelled) return null
                const dimmed = focusKey != null && focusKey !== key
                return (
                  <g key={`end-${key}`} opacity={dimmed ? 0.18 : 1} pointerEvents="none">
                    <EndLabel
                      x={
                        last.x
                        + (chart.minSeason !== chart.maxSeason ? entry.dxEnd || 0 : 0)
                        + chart.markerSize / 2
                        + 5
                      }
                      y={last.y}
                      color="var(--ink-muted)"
                    >
                      {endValueLabel(last.value, activeMode)}
                    </EndLabel>
                  </g>
                )
              })}
            </svg>
          </div>
        </div>
      )}
    </div>
  )
}

export default SeasonTimelineChart
