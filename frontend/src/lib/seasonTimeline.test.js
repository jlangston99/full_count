/*
 * FILE GUIDE — seasonTimeline.test.js
 * What this is: Unit tests for SIM-343 season timeline chart helpers.
 * What the user sees: N/A — CLI tests for gaps, scales, and tick labels.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  computeJitterOffsets,
  jitterDyFor,
  jitterDxFor,
  chronologicalPoints,
  contiguousSegments,
  defaultTimelineMode,
  filterTimelineByTopN,
  formatTimelineTick,
  isContinuousTimelineMode,
  isLeaderPoint,
  modeHasPoints,
  niceGamesBackScale,
  normalizeModeSeries,
  resolveTimelineTopN,
  scaleForMode,
  seriesLedAtLeastOnce,
  sortSeriesForDraw,
  timelineMarkerSize,
  timelineSeriesKey,
} from './seasonTimeline.js'

describe('seasonTimeline helpers', () => {
  it('sorts points and drops null values', () => {
    const points = chronologicalPoints([
      { season: 2002, value: 3 },
      { season: 2000, value: null },
      { season: 2001, value: 0 },
    ])
    assert.deepEqual(
      points.map((row) => row.season),
      [2001, 2002],
    )
    assert.equal(points[0].value, 0)
  })

  it('breaks segments across missing seasons', () => {
    const segments = contiguousSegments([
      { season: 2000, value: 0 },
      { season: 2001, value: 2 },
      { season: 2004, value: 1 },
      { season: 2005, value: 4 },
    ])
    assert.equal(segments.length, 2)
    assert.deepEqual(
      segments[0].map((row) => row.season),
      [2000, 2001],
    )
    assert.deepEqual(
      segments[1].map((row) => row.season),
      [2004, 2005],
    )
  })

  it('keeps tournament timelines connected across skipped seasons', () => {
    const segments = contiguousSegments(
      [
        { season: 2000, value: 2 },
        { season: 2002, value: 1 },
        { season: 2005, value: 3 },
      ],
      { breakOnSeasonGaps: false },
    )
    assert.equal(segments.length, 1)
    assert.deepEqual(
      segments[0].map((row) => row.season),
      [2000, 2002, 2005],
    )
  })

  it('keeps national-team tournament modes continuous but league and tier paths gapped', () => {
    // SIM-473 UAT: national events (Copa America) are serialized under
    // `tournaments`, not a separate national-only mode key.
    assert.equal(isContinuousTimelineMode({ key: 'tournaments' }), true)
    assert.equal(isContinuousTimelineMode({ key: 'finishes' }), true)
    assert.equal(isContinuousTimelineMode({ key: 'gac' }), true)
    assert.equal(isContinuousTimelineMode({ key: 'league' }), false)
    assert.equal(isContinuousTimelineMode({ key: 'xii' }), false)
    assert.equal(isContinuousTimelineMode({ key: 'xxi' }), false)
    assert.equal(isContinuousTimelineMode({ key: 'playoffs' }), false)
    assert.equal(isContinuousTimelineMode({ key: 'tournaments', y_metric: 'placement' }), true)

    const nationalEventPoints = [
      { season: 2001, value: 13 },
      { season: 2003, value: 17 },
    ]
    const segments = contiguousSegments(nationalEventPoints, {
      breakOnSeasonGaps: !isContinuousTimelineMode({ key: 'tournaments' }),
    })
    assert.equal(segments.length, 1)
    assert.deepEqual(segments[0].map((row) => row.season), [2001, 2003])
  })

  it('builds a games-back scale from zero', () => {
    const scale = niceGamesBackScale([0, 4.5, 12])
    assert.equal(scale.min, 0)
    assert.ok(scale.max >= 12)
    assert.equal(scale.ticks[0], 0)
  })

  it('uses discrete placement ticks with champion at 1', () => {
    const scale = scaleForMode({ y_metric: 'placement' }, [
      { season: 2001, value: 1 },
      { season: 2002, value: 5 },
    ])
    assert.equal(scale.min, 1)
    assert.equal(scale.max, 5)
    assert.equal(scale.ticks[0], 1)
  })

  it('formats placement and tier ticks', () => {
    assert.equal(formatTimelineTick(1, { y_metric: 'placement' }), '1st')
    assert.equal(formatTimelineTick(2, { y_metric: 'placement' }), '2nd')
    assert.equal(formatTimelineTick(3, { y_metric: 'tier' }), 'III')
    assert.equal(formatTimelineTick(0, { y_metric: 'games_back' }), '0')
  })

  it('defaults to league when that mode has points', () => {
    const key = defaultTimelineMode([
      { key: 'league', points: [{ season: 2000, value: 1 }] },
      { key: 'playoffs', points: [{ season: 2000, value: 1 }] },
    ])
    assert.equal(key, 'league')
  })

  it('detects points on multi-series modes', () => {
    assert.equal(
      modeHasPoints({
        key: 'league',
        series: [{ team_id: 1, points: [{ season: 2000, value: 0 }] }],
      }),
      true,
    )
    assert.equal(modeHasPoints({ key: 'league', series: [{ team_id: 1, points: [] }] }), false)
  })

  it('normalizes multi-series and legacy single-series modes', () => {
    const multi = normalizeModeSeries({
      key: 'league',
      series: [
        {
          team_id: 2,
          team: { id: 2, abbreviation: 'BET', color_primary: '#166534' },
          points: [{ season: 2000, value: 5 }],
        },
        {
          team_id: 1,
          team: { id: 1, abbreviation: 'ALA', color_secondary: '#9b1b1e' },
          points: [{ season: 2000, value: 0 }],
        },
      ],
    })
    assert.equal(multi.length, 2)
    assert.equal(multi[0].teamId, 2)
    assert.equal(multi[1].color, '#9b1b1e')

    const single = normalizeModeSeries({
      key: 'league',
      points: [{ season: 2001, value: 3 }],
      team: { id: 9, abbreviation: 'SOLO', color_primary: '#1e3a5f' },
    })
    assert.equal(single.length, 1)
    assert.equal(single[0].teamId, 9)
    assert.equal(single[0].points[0].value, 3)
  })

  it('detects leader points for GB and placement modes', () => {
    assert.equal(isLeaderPoint({ value: 0 }, { y_metric: 'games_back' }), true)
    assert.equal(isLeaderPoint({ value: 2 }, { y_metric: 'games_back' }), false)
    assert.equal(isLeaderPoint({ value: 1 }, { y_metric: 'placement' }), true)
    assert.equal(isLeaderPoint({ value: 3 }, { y_metric: 'placement' }), false)
  })

  it('filters series that led at least once', () => {
    const entry = {
      teamId: 1,
      points: [
        { season: 2000, value: 4 },
        { season: 2001, value: 0 },
      ],
    }
    assert.equal(seriesLedAtLeastOnce(entry, { y_metric: 'games_back' }), true)
    assert.equal(
      seriesLedAtLeastOnce(
        { teamId: 2, points: [{ season: 2000, value: 5 }] },
        { y_metric: 'games_back' },
      ),
      false,
    )
  })

  it('sizes markers for density and draws focused series last', () => {
    assert.equal(timelineMarkerSize({ multi: false }), 20)
    assert.ok(timelineMarkerSize({ multi: true }) <= 16)
    assert.ok(timelineMarkerSize({ multi: true, pointCount: 80, seasonSpan: 30 }) <= 18)
    assert.equal(timelineMarkerSize({ multi: true, pointCount: 9, seasonSpan: 0 }), 12)
    const ordered = sortSeriesForDraw(
      [
        { teamId: 1, color: '#111' },
        { teamId: 2, color: '#222' },
      ],
      '1',
    )
    assert.equal(timelineSeriesKey(ordered[ordered.length - 1]), '1')
  })

  it('resolves and filters tournament Top N finishes', () => {
    const timeline = {
      default_top_n: 4,
      allowed_top_n: [1, 2, 4, 8],
      teams: [
        { id: 1, abbreviation: 'ALA' },
        { id: 2, abbreviation: 'BET' },
      ],
      modes: [
        {
          key: 'finishes',
          y_metric: 'placement',
          series: [
            {
              team_id: 1,
              team: { id: 1, abbreviation: 'ALA' },
              points: [
                { season: 2000, value: 1 },
                { season: 2001, value: 5 },
              ],
            },
            {
              team_id: 2,
              team: { id: 2, abbreviation: 'BET' },
              points: [{ season: 2001, value: 5 }],
            },
          ],
        },
      ],
    }
    assert.equal(resolveTimelineTopN(timeline), 4)
    assert.equal(resolveTimelineTopN(timeline, 5), 4)
    assert.equal(resolveTimelineTopN(timeline, 8), 8)

    const filtered = filterTimelineByTopN(timeline, 4)
    assert.equal(filtered.modes[0].y_max, 4)
    assert.equal(filtered.modes[0].series.length, 1)
    assert.equal(filtered.modes[0].series[0].team_id, 1)
    assert.deepEqual(
      filtered.modes[0].series[0].points.map((point) => point.value),
      [1],
    )
  })
})

describe('computeJitterOffsets (SIM-435)', () => {
  const series = (id, points) => ({ teamId: id, team: { id }, points })
  const placementScale = { min: 1, max: 5, ticks: [1, 2, 3, 4, 5] }
  const base = { yScale: placementScale, innerHeight: 300, metric: 'placement', multi: true }
  const dyOf = (result, id, season) => jitterDyFor(result, String(id), season)

  it('gives no offset to unique points', () => {
    const result = computeJitterOffsets(
      [series(1, [{ season: 2000, value: 1 }]), series(2, [{ season: 2000, value: 3 }])],
      base,
    )
    assert.equal(dyOf(result, 1, 2000), 0)
    assert.equal(dyOf(result, 2, 2000), 0)
    assert.equal(result.active, false)
  })

  it('spreads two tied clubs symmetrically', () => {
    const result = computeJitterOffsets(
      [series(1, [{ season: 2000, value: 1 }]), series(2, [{ season: 2000, value: 1 }])],
      base,
    )
    const a = dyOf(result, 1, 2000)
    const b = dyOf(result, 2, 2000)
    assert.ok(a < 0 && b > 0)
    assert.equal(a, -b)
    assert.equal(b - a, 14)
    assert.equal(result.active, true)
  })

  it('keeps five tied clubs inside 55% of a tick band and is deterministic', () => {
    const five = [1, 2, 3, 4, 5].map((id) => series(id, [{ season: 2000, value: 2 }]))
    const result = computeJitterOffsets(five, base)
    const bandPx = 300 / 4
    const offsets = [1, 2, 3, 4, 5].map((id) => dyOf(result, id, 2000))
    for (const offset of offsets) {
      assert.ok(Math.abs(offset) <= 0.55 * bandPx + 1e-9)
    }
    assert.deepEqual(offsets, [-28, -14, 0, 14, 28])
    assert.deepEqual(computeJitterOffsets(five, base).dy, result.dy)
  })

  it('caps the spread in dense scales so tiers never read as a neighbour', () => {
    const many = Array.from({ length: 12 }, (_, i) => series(i + 1, [{ season: 2000, value: 1 }]))
    const result = computeJitterOffsets(many, {
      yScale: { min: 1, max: 13, ticks: [1, 13] },
      innerHeight: 240,
      metric: 'tier',
      multi: true,
    })
    const bandPx = 240 / 12
    for (let id = 1; id <= 12; id += 1) {
      assert.ok(Math.abs(dyOf(result, id, 2000)) <= 0.85 * bandPx + 1e-9)
    }
  })

  it('keeps a stable lane order across seasons', () => {
    const result = computeJitterOffsets(
      [
        series(1, [{ season: 2000, value: 1 }, { season: 2001, value: 2 }]),
        series(2, [{ season: 2000, value: 1 }, { season: 2001, value: 2 }]),
        series(3, [{ season: 2000, value: 1 }, { season: 2001, value: 2 }]),
      ],
      base,
    )
    for (const season of [2000, 2001]) {
      assert.ok(dyOf(result, 1, season) < dyOf(result, 2, season))
      assert.ok(dyOf(result, 2, season) < dyOf(result, 3, season))
    }
  })

  it('excludes hidden series (only passed series are offset)', () => {
    const all = [
      series(1, [{ season: 2000, value: 1 }]),
      series(2, [{ season: 2000, value: 1 }]),
      series(3, [{ season: 2000, value: 1 }]),
    ]
    const three = computeJitterOffsets(all, base)
    const afterHide = computeJitterOffsets(all.filter((entry) => entry.teamId !== 3), base)
    assert.ok(Math.abs(dyOf(afterHide, 1, 2000)) < Math.abs(dyOf(three, 1, 2000)))
    assert.equal(dyOf(afterHide, 3, 2000), 0)
    const leaderOnly = computeJitterOffsets([all[0]], base)
    assert.equal(dyOf(leaderOnly, 1, 2000), 0)
    assert.equal(leaderOnly.active, false)
  })

  it('returns all zeros for non-multi views', () => {
    const result = computeJitterOffsets(
      [series(1, [{ season: 2000, value: 1 }]), series(2, [{ season: 2000, value: 1 }])],
      { ...base, multi: false },
    )
    assert.equal(dyOf(result, 1, 2000), 0)
    assert.equal(dyOf(result, 2, 2000), 0)
    assert.equal(result.active, false)
  })

  it('clusters near-tied games-back values but not far ones', () => {
    const result = computeJitterOffsets(
      [
        series(1, [{ season: 2000, value: 0 }]),
        series(2, [{ season: 2000, value: 0.1 }]),
        series(3, [{ season: 2000, value: 10 }]),
      ],
      {
        yScale: { min: 0, max: 20, ticks: [0, 5, 10, 15, 20] },
        innerHeight: 300,
        metric: 'games_back',
        multi: true,
      },
    )
    assert.notEqual(dyOf(result, 1, 2000), dyOf(result, 2, 2000))
    assert.equal(dyOf(result, 3, 2000), 0)
  })

  it('beeswarms dense single-season stacks horizontally and vertically', () => {
    const dense = Array.from({ length: 12 }, (_, i) =>
      series(i + 1, [{ season: 2001, value: i < 3 ? 4 : i < 7 ? 5 : 6 }]),
    )
    const result = computeJitterOffsets(dense, {
      ...base,
      yScale: { min: 1, max: 9, ticks: [1, 2, 3, 4, 5, 6, 7, 8, 9] },
      innerHeight: 300,
      singleSeason: true,
    })
    const dxs = dense.map((entry) => jitterDxFor(result, String(entry.teamId), 2001))
    const dys = dense.map((entry) => jitterDyFor(result, String(entry.teamId), 2001))

    assert.equal(new Set(dxs).size > 1, true)
    assert.ok(Math.max(...dxs.map(Math.abs)) <= 36)
    assert.equal(new Set(dys).size > 1, true)
    assert.equal(timelineMarkerSize({ multi: true, pointCount: dense.length, seasonSpan: 0 }), 12)
  })

  it('includes nearby placements in the same overlap cluster', () => {
    const result = computeJitterOffsets(
      [
        series(1, [{ season: 2000, value: 4 }]),
        series(2, [{ season: 2000, value: 4.2 }]),
      ],
      {
        ...base,
        yScale: { min: 1, max: 9, ticks: [1, 2, 3, 4, 5, 6, 7, 8, 9] },
        innerHeight: 300,
      },
    )
    assert.notEqual(dyOf(result, 1, 2000), dyOf(result, 2, 2000))
  })

  it('staggers end logos horizontally only for end clusters larger than three', () => {
    const four = [1, 2, 3, 4].map((id) => series(id, [{ season: 2000, value: 1 }]))
    const withFour = computeJitterOffsets(four, base)
    const dxs = [1, 2, 3, 4].map((id) => withFour.dxEnd.get(String(id)))
    assert.ok(dxs.every((dx) => Math.abs(dx) <= 36))
    assert.ok(dxs[0] < dxs[3])
    const three = computeJitterOffsets(four.slice(0, 3), base)
    assert.deepEqual([1, 2, 3].map((id) => three.dxEnd.get(String(id))), [0, 0, 0])
  })
})
