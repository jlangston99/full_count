/*
 * FILE GUIDE — seasonTimeline.js
 * What this is: Pure helpers for season timeline charts (SIM-343).
 * What the user sees: Season-by-season GB / placement / XII-tier curves on
 *   Team Detail (single club or nation) and League Detail (all clubs overlay).
 * API endpoints: None; shapes GET /api/teams/:id/timeline and
 *   GET /api/leagues/:id/timeline for the SVG chart.
 */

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

/**
 * Sort timeline points ascending by season, dropping invalid rows.
 */
export function chronologicalPoints(points = []) {
  return [...points]
    .filter((point) => point?.season != null && point.value != null && !Number.isNaN(Number(point.value)))
    .map((point) => ({ ...point, season: Number(point.season), value: Number(point.value) }))
    .sort((left, right) => left.season - right.season)
}

/** @deprecated Prefer chronologicalPoints */
export const normalizeTimelinePoints = chronologicalPoints

/**
 * Split sorted points into contiguous season runs (gaps break the line).
 */
export function contiguousSegments(points = [], { breakOnSeasonGaps = true } = {}) {
  const ordered = chronologicalPoints(points)
  if (!ordered.length) {
    return []
  }
  const segments = [[ordered[0]]]
  for (let index = 1; index < ordered.length; index += 1) {
    const point = ordered[index]
    const previous = ordered[index - 1]
    if (breakOnSeasonGaps && point.season - previous.season > 1) {
      segments.push([point])
    } else {
      segments[segments.length - 1].push(point)
    }
  }
  return segments
}

/**
 * Inclusive season domain from points, or null when empty.
 */
export function seasonDomain(points = []) {
  const seasons = chronologicalPoints(points).map((point) => point.season)
  if (!seasons.length) {
    return null
  }
  return { min: Math.min(...seasons), max: Math.max(...seasons) }
}

/**
 * Nice continuous scale for games-back (always includes 0).
 */
export function niceGamesBackScale(values, tickCount = 5) {
  const maxValue = values.length ? Math.max(0, ...values) : 0
  if (maxValue <= 0) {
    return { min: 0, max: 1, ticks: [0, 1] }
  }
  const rawStep = maxValue / Math.max(1, tickCount - 1)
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
  const niceMax = Math.ceil(maxValue / step) * step
  const ticks = []
  for (let value = 0; value <= niceMax + step * 0.001; value += step) {
    ticks.push(Number(value.toFixed(6)))
  }
  return { min: 0, max: niceMax, ticks }
}

/** @deprecated Prefer niceGamesBackScale */
export const niceValueScale = niceGamesBackScale

/**
 * Integer Y scale for placement / conference tier (1‥N).
 */
export function discreteValueScale(values, { minFloor = 1, maxCeil = null } = {}) {
  if (!values.length) {
    const max = maxCeil != null ? maxCeil : minFloor + 1
    return { min: minFloor, max, ticks: [minFloor, max] }
  }
  const min = Math.min(minFloor, ...values)
  let max = Math.max(...values, min + 1)
  if (maxCeil != null) {
    max = Math.max(max, maxCeil)
  }
  const ticks = []
  const span = max - min
  const step = span <= 8 ? 1 : Math.ceil(span / 6)
  for (let value = min; value <= max; value += step) {
    ticks.push(value)
  }
  if (ticks[ticks.length - 1] !== max) {
    ticks.push(max)
  }
  return { min, max, ticks }
}

/** @deprecated Prefer discreteValueScale */
export const discreteTicks = discreteValueScale

function modeMetric(mode) {
  if (mode?.y_metric) return mode.y_metric
  if (mode?.key === 'league') return 'games_back'
  if (mode?.key === 'xxi' || mode?.key === 'xii') return 'tier'
  return 'placement'
}

/** Y metric for a timeline mode: games_back | tier | placement. */
export const timelineModeMetric = modeMetric

/**
 * True for event-placement timelines whose line should connect actual
 * appearances even when the event skips seasons (Copa America, GAC, tournament
 * family modes). League GB and conference-tier paths keep season gaps.
 *
 * National team events such as Copa America are serialized under the
 * `tournaments` key by backend/team_timeline.py, so they must be covered here.
 */
export function isContinuousTimelineMode(mode) {
  const key = typeof mode === 'string' ? mode : mode?.key
  return ['finishes', 'tournaments', 'gac'].includes(key)
}

/**
 * Y scale for the active timeline mode.
 */
export function scaleForMode(mode, points = []) {
  const values = chronologicalPoints(points).map((point) => point.value)
  const metric = modeMetric(mode)
  if (metric === 'games_back') {
    return niceGamesBackScale(values)
  }
  if (metric === 'tier') {
    return discreteValueScale(values, {
      minFloor: mode?.y_min ?? 1,
      maxCeil: mode?.y_max ?? 13,
    })
  }
  return discreteValueScale(values, { minFloor: mode?.y_min ?? 1 })
}

const ROMAN = ['I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X', 'XI', 'XII', 'XIII']

/**
 * Axis / tooltip tick label for a mode.
 */
export function formatTimelineTick(value, mode) {
  if (value == null || Number.isNaN(Number(value))) {
    return '—'
  }
  const numeric = Number(value)
  const metric = modeMetric(mode)
  if (metric === 'games_back') {
    return Number.isInteger(numeric) ? String(numeric) : numeric.toFixed(1)
  }
  if (metric === 'tier') {
    const index = Math.round(numeric) - 1
    return ROMAN[index] || `C${Math.round(numeric)}`
  }
  const place = Math.round(numeric)
  if (place === 1) return '1st'
  if (place === 2) return '2nd'
  if (place === 3) return '3rd'
  return `${place}th`
}

/**
 * True when a mode has at least one plotted point (single or multi-series).
 */
export function modeHasPoints(mode) {
  if (!mode) return false
  if ((mode.points || []).length > 0) return true
  return (mode.series || []).some((entry) => (entry.points || []).length > 0)
}

/**
 * Flatten mode.series and legacy mode.points into chart series rows.
 */
export function normalizeModeSeries(mode, teamsById = {}) {
  if (!mode) return []
  if (Array.isArray(mode.series) && mode.series.length) {
    return mode.series
      .map((entry, index) => {
        const teamId = entry.team_id ?? entry.team?.id
        const team = entry.team || teamsById[teamId] || null
        const points = chronologicalPoints(entry.points || [])
        if (!points.length) return null
        return {
          teamId,
          team,
          points,
          color: seriesStrokeColor(team, index),
        }
      })
      .filter(Boolean)
  }
  const points = chronologicalPoints(mode.points || [])
  if (!points.length) return []
  const team = mode.team || teamsById[mode.team_id] || null
  return [
    {
      teamId: mode.team_id ?? team?.id ?? null,
      team,
      points,
      color: seriesStrokeColor(team, 0),
    },
  ]
}

/**
 * Stroke color from team brand, with a stable palette fallback.
 */
export function seriesStrokeColor(team, index = 0) {
  const primary = team?.color_primary
  const secondary = team?.color_secondary
  const candidate = secondary || primary
  if (
    candidate &&
    typeof candidate === 'string' &&
    candidate.toLowerCase() !== '#1c1917' &&
    candidate.toLowerCase() !== '#0f172a' &&
    candidate.toLowerCase() !== '#155e75'
  ) {
    return candidate
  }
  return FALLBACK_COLORS[index % FALLBACK_COLORS.length]
}

/**
 * Prefer league when it has points; otherwise the first mode with data.
 */
export function defaultTimelineMode(modes = []) {
  if (!modes.length) {
    return null
  }
  const league = modes.find((mode) => mode.key === 'league' && modeHasPoints(mode))
  if (league) return league.key
  const withPoints = modes.find((mode) => modeHasPoints(mode))
  return (withPoints || modes[0]).key
}

/** @deprecated Prefer defaultTimelineMode */
export const pickDefaultMode = (modes = []) => {
  const key = defaultTimelineMode(modes)
  return modes.find((mode) => mode.key === key) || null
}

/**
 * Pick evenly spaced season year labels for the X axis.
 */
export function pickSeasonTicks(minSeason, maxSeason, count = 8) {
  if (minSeason == null || maxSeason == null) {
    return []
  }
  if (minSeason === maxSeason) {
    return [minSeason]
  }
  const span = maxSeason - minSeason
  if (span + 1 <= count) {
    return Array.from({ length: span + 1 }, (_, index) => minSeason + index)
  }
  const ticks = []
  const step = span / (count - 1)
  for (let i = 0; i < count; i += 1) {
    ticks.push(Math.round(minSeason + i * step))
  }
  return [...new Set(ticks)]
}

/**
 * Build an SVG path that breaks across missing seasons (visual gaps).
 */
export function buildGappedLinePath(points, { xForSeason, yForValue }) {
  const segments = contiguousSegments(points)
  return segments
    .map((segment) =>
      segment
        .map((point, index) => {
          const x = xForSeason(point.season)
          const y = yForValue(point.value)
          return `${index === 0 ? 'M' : 'L'} ${x.toFixed(1)} ${y.toFixed(1)}`
        })
        .join(' '),
    )
    .filter(Boolean)
    .join(' ')
}

/**
 * True when a point is the top of the chart for its mode (0 GB / #1 / tier I).
 */
export function isLeaderPoint(point, mode) {
  if (point?.value == null) return false
  const metric = modeMetric(mode)
  const value = Number(point.value)
  if (metric === 'games_back') {
    return value <= 0
  }
  return Math.round(value) === 1
}

/**
 * Series that led at least once (for “Leaders” density filter on overlays).
 */
export function seriesLedAtLeastOnce(entry, mode) {
  return (entry?.points || []).some((point) => isLeaderPoint(point, mode))
}

/**
 * Marker size: denser multi-team overlays use slightly smaller logos.
 */
export function timelineMarkerSize({ multi = false, pointCount = 0, seasonSpan = 0 } = {}) {
  // SIM-435 P2: end logos stay modest next to thin Elo-style lines.
  if (!multi) return 20
  if (pointCount >= 9 && seasonSpan <= 1) return 12
  const crowded = pointCount > 48 || seasonSpan > 20
  if (crowded) return 14
  if (pointCount > 24) return 15
  return 16
}

/** Max vertical gap (px) at which two clubs in one season count as overlapping. */
export const JITTER_CLUSTER_PX = 18
/** Max px between neighbouring lanes in a cluster. */
export const JITTER_MAX_STEP_PX = 14
/** Total half-spread never exceeds this fraction of one tick band. */
export const JITTER_MAX_BAND_FRACTION = 0.85
/** Max horizontal stagger (px) for season beeswarm logos/labels. */
export const JITTER_MAX_DX_PX = 36

/**
 * Deterministic vertical lane offsets so overlapping clubs stay visible (SIM-435).
 *
 * Per season, visible series whose points land within JITTER_CLUSTER_PX of one another
 * (vertically) form a cluster. Lanes are ordered by input series order (pass the stable
 * legend order, not the focus-sorted draw order) and spread symmetrically around the
 * true Y: offset_i = (i - (n - 1) / 2) * step, step = min(JITTER_MAX_STEP_PX, 2 * JITTER_MAX_BAND_FRACTION * tick band / (n - 1)).
 * Offsets are visual only; callers keep true values for tooltips / reference / leader ring.
 *
 * @param {Array<{teamId?, team?, color?, points: Array<{season:number,value:number}>}>} series
 * @param {{ yScale: {min:number,max:number,ticks?:number[]}, innerHeight: number,
 *   metric?: string, multi?: boolean }} options
 * @returns {{ dy: Map<string, Map<number, number>>, dxEnd: Map<string, number>, active: boolean }}
 *   dy in px (positive = down); dxEnd is a tiny x nudge (px) for each series' end logo/label.
 */
export function computeJitterOffsets(series = [], options = {}) {
  const { yScale, innerHeight, metric = 'placement', multi = true, singleSeason = false } = options
  const dy = new Map()
  const dxEnd = new Map()
  const dx = new Map()
  const keyed = (series || []).map((entry, index) => ({
    entry,
    index,
    key: timelineSeriesKey(entry),
    points: chronologicalPoints(entry?.points || []),
  }))
  for (const { key, points } of keyed) {
    const bySeason = new Map()
    for (const point of points) bySeason.set(point.season, 0)
    dy.set(key, bySeason)
    dxEnd.set(key, 0)
    dx.set(key, new Map())
  }
  const range = yScale ? Number(yScale.max) - Number(yScale.min) : 0
  if (!multi || keyed.length < 2 || !(range > 0) || !(innerHeight > 0)) {
    return { dy, dx, dxEnd, active: false }
  }

  const pxPerUnit = innerHeight / range
  const ticks = yScale.ticks || []
  const tickStep = ticks.length > 1 ? Math.abs(ticks[1] - ticks[0]) : range
  // Discrete metrics: one unit is a tier/placement band; continuous: one tick step.
  const bandPx =
    metric === 'games_back' ? tickStep * pxPerUnit : Math.min(1, tickStep) * pxPerUnit

  const bySeason = new Map()
  for (const { key, index, points } of keyed) {
    for (const point of points) {
      if (!bySeason.has(point.season)) bySeason.set(point.season, [])
      bySeason.get(point.season).push({ key, index, py: (point.value - yScale.min) * pxPerUnit })
    }
  }

  // lane position lookup for end-of-line stagger: key -> season -> { lane, size }
  const lanes = new Map()
  let active = false
  for (const [season, items] of bySeason) {
    if (items.length < 2) continue
    const sorted = [...items].sort((left, right) => left.py - right.py || left.index - right.index)
    const clusters = []
    for (const item of sorted) {
      const current = clusters[clusters.length - 1]
      if (current && item.py - current[current.length - 1].py < JITTER_CLUSTER_PX) {
        current.push(item)
      } else {
        clusters.push([item])
      }
    }
    for (const cluster of clusters) {
      const n = cluster.length
      if (n < 2) continue
      const step = Math.min(
        JITTER_MAX_STEP_PX,
        (2 * JITTER_MAX_BAND_FRACTION * bandPx) / (n - 1),
      )
      const ordered = [...cluster].sort((left, right) => left.index - right.index)
      ordered.forEach((item, lane) => {
        const offset = (lane - (n - 1) / 2) * step
        dy.get(item.key).set(season, offset)
        if (offset !== 0) active = true
        if (!lanes.has(item.key)) lanes.set(item.key, new Map())
        lanes.get(item.key).set(season, { lane, size: n })
        if (singleSeason) {
          const horizontalStep = Math.min(
            JITTER_MAX_DX_PX / Math.max(1, (n - 1) / 2),
            JITTER_MAX_DX_PX / 3,
          )
          const dxOffset = (lane - (n - 1) / 2) * horizontalStep
          dx.get(item.key).set(season, Math.max(-JITTER_MAX_DX_PX, Math.min(JITTER_MAX_DX_PX, dxOffset)))
        }
      })
    }
  }

  // J3: stagger end logos/labels horizontally when the end cluster is > 3.
  for (const { key, points } of keyed) {
    const last = points[points.length - 1]
    const info = last ? lanes.get(key)?.get(last.season) : null
    if (info && info.size > 3) {
      const centered = info.lane - (info.size - 1) / 2
      const step = Math.min(JITTER_MAX_DX_PX / 3, JITTER_MAX_DX_PX / Math.max(1, (info.size - 1) / 2))
      dxEnd.set(key, Math.max(-JITTER_MAX_DX_PX, Math.min(JITTER_MAX_DX_PX, centered * step)))
    }
  }

  return { dy, dx, dxEnd, active }
}

/**
 * Look up a jitter dy (px) for a series/season; 0 when absent.
 */
export function jitterDyFor(jitter, seriesKey, season) {
  return jitter?.dy?.get(seriesKey)?.get(season) ?? 0
}

/**
 * Look up a jitter dx (px) for a series/season; 0 when absent.
 */
export function jitterDxFor(jitter, seriesKey, season) {
  return jitter?.dx?.get(seriesKey)?.get(season) ?? 0
}

/**
 * Stable series key for legend / hide / focus state.
 */
export function timelineSeriesKey(entry) {
  return String(entry?.teamId ?? entry?.team?.id ?? entry?.color ?? 'series')
}

/**
 * Draw order: focused series last so logos/lines sit on top of the stack.
 */
export function sortSeriesForDraw(series = [], focusKey = null) {
  if (!focusKey) return series
  return [...series].sort((left, right) => {
    const leftFocus = timelineSeriesKey(left) === focusKey ? 1 : 0
    const rightFocus = timelineSeriesKey(right) === focusKey ? 1 : 0
    return leftFocus - rightFocus
  })
}

/**
 * Resolve Top N for tournament finishes timelines (SIM-433).
 * Prefers default_top_n when allowed; otherwise nearest allowed ≤ preferred.
 */
export function resolveTimelineTopN(timeline, preferred = null) {
  const allowed = [...(timeline?.allowed_top_n || [])]
    .map((value) => Number(value))
    .filter((value) => Number.isFinite(value) && value >= 1)
    .sort((left, right) => left - right)
  if (!allowed.length) {
    return preferred != null ? Number(preferred) : Number(timeline?.default_top_n) || 4
  }
  const want =
    preferred != null && Number.isFinite(Number(preferred))
      ? Number(preferred)
      : Number(timeline?.default_top_n) || 4
  if (allowed.includes(want)) return want
  const below = allowed.filter((value) => value <= want)
  return below.length ? below[below.length - 1] : allowed[0]
}

/**
 * Filter a multi-series timeline to finishes within Top N (placement ≤ N).
 * Caps y_max to N so the chart scale matches the selected depth.
 */
export function filterTimelineByTopN(timeline, topN) {
  if (!timeline || topN == null || !Number.isFinite(Number(topN))) {
    return timeline
  }
  const limit = Number(topN)
  const modes = (timeline.modes || []).map((mode) => {
    const series = (mode.series || [])
      .map((entry) => {
        const points = chronologicalPoints(entry.points || []).filter((point) => point.value <= limit)
        if (!points.length) return null
        return { ...entry, points }
      })
      .filter(Boolean)
    const points = chronologicalPoints(mode.points || []).filter((point) => point.value <= limit)
    return {
      ...mode,
      series,
      points,
      y_max: mode.y_metric === 'placement' || mode.y_metric == null ? limit : mode.y_max,
    }
  })
  const teamsFromSeries = new Set()
  for (const mode of modes) {
    for (const entry of mode.series || []) {
      if (entry.team_id != null) teamsFromSeries.add(entry.team_id)
      else if (entry.team?.id != null) teamsFromSeries.add(entry.team.id)
    }
  }
  const teams = (timeline.teams || []).filter((team) => teamsFromSeries.has(team.id))
  return {
    ...timeline,
    teams: teams.length ? teams : timeline.teams,
    modes,
  }
}
