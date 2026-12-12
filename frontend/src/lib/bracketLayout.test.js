/*
 * FILE GUIDE — bracketLayout.test.js
 * What this is: Unit tests for bracket slot parsing, GF loss map, row paint, and tree layout (SIM-351 / SIM-352 / SIM-356).
 * What the user sees: N/A — CLI tests.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  bracketConnectorPaths,
  bracketTeamRowStyle,
  buildSeriesScoreColumns,
  chartLayoutForBestOf,
  collapsedL2OpeningLabel,
  feederMatchIndexes,
  isCompactBracketTree,
  layoutBracketPreferred,
  layoutBracketTree,
  buildBracketSeries,
  lossesByTeamIdFromEntries,
  matchupGridClassName,
  parseBracketSlot,
  bracketTreeTitle,
  roundLabel,
  shouldCollapseL2OpeningRounds,
  treeLayoutHasOverlap,
  treeLayoutIsFeasible,
} from './bracketLayout.js'
import { getBrandRowStyle } from './format.js'

function seriesSlots(tree, rounds) {
  return rounds.flatMap((count, roundOffset) =>
    Array.from({ length: count }, (_, matchOffset) => ({
      slot: `${tree}-R${roundOffset + 1}-M${matchOffset + 1}`,
      tree,
      round: roundOffset + 1,
      matchIndex: matchOffset + 1,
    })),
  )
}

describe('bracketTreeTitle (SIM-525 classic SE)', () => {
  it('uses Bracket for pure single-elim W-only views', () => {
    assert.equal(bracketTreeTitle('W', { treesPresent: ['W'] }), 'Bracket')
  })

  it('keeps Winners Bracket when losers trees are present', () => {
    assert.equal(bracketTreeTitle('W', { treesPresent: ['W', 'L'] }), 'Winners Bracket')
  })
})

describe('series scoreboard columns (SIM-412)', () => {
  const away = { id: 10, name: 'Away' }
  const home = { id: 20, name: 'Home' }

  it('pads to bestOf and maps scores to top/bottom teams', () => {
    const columns = buildSeriesScoreColumns(
      [
        {
          series_game_number: 1,
          best_of: 5,
          game: {
            id: 101,
            status: 'final',
            away_team: away,
            home_team: home,
            away_score: 4,
            home_score: 2,
          },
        },
        {
          series_game_number: 2,
          best_of: 5,
          game: {
            id: 102,
            status: 'final',
            away_team: away,
            home_team: home,
            away_score: 1,
            home_score: 5,
          },
        },
      ],
      5,
      { topTeamId: home.id, bottomTeamId: away.id },
    )

    assert.equal(columns.length, 5)
    assert.deepEqual(
      columns.map((column) => [column.topScore, column.bottomScore, column.played, column.gameId]),
      [
        [2, 4, true, 101],
        [5, 1, true, 102],
        [null, null, false, null],
        [null, null, false, null],
        [null, null, false, null],
      ],
    )
    assert.equal(columns[0].topWon, false)
    assert.equal(columns[0].bottomWon, true)
    assert.equal(columns[1].topWon, true)
  })

  it('keeps a single pending column for empty 1G series', () => {
    const columns = buildSeriesScoreColumns([], 1)
    assert.equal(columns.length, 1)
    assert.equal(columns[0].played, false)
    assert.equal(columns[0].topScore, null)
  })

  it('sizes chart columns so a bold 20-char name strip can show', () => {
    // SIM-470: single-round flat grid is always 1 / 2 / 3 — never shrink Bo≥5 to 2-wide.
    assert.match(matchupGridClassName(1), /lg:grid-cols-3/)
    assert.match(matchupGridClassName(3), /lg:grid-cols-3/)
    assert.match(matchupGridClassName(5), /lg:grid-cols-3/)
    assert.match(matchupGridClassName(7), /sm:grid-cols-2/)
    assert.doesNotMatch(matchupGridClassName(5), /md:grid-cols-2/)
    assert.doesNotMatch(matchupGridClassName(1), /xl:grid-cols-4/)
    const oneGame = chartLayoutForBestOf(1)
    const bo3 = chartLayoutForBestOf(3)
    const bo7 = chartLayoutForBestOf(7)
    assert.ok(oneGame.columnWidth < bo7.columnWidth)
    // SIM-431: bold ~20ch at compact 13px (nameStrip 196) + chrome/scores; wider than SIM-420's 300.
    assert.ok(oneGame.columnWidth >= 350)
    assert.ok(bo3.columnWidth >= oneGame.columnWidth)
    assert.ok(bo7.columnWidth >= bo3.columnWidth)
    // 1G = nameStrip(196) + chrome(104) + scoreStrip(56) = 356
    assert.equal(oneGame.columnWidth, 356)
  })

  it('sizes match height so compact h-8 logos are not clipped', () => {
    // Compact chrome ≈ header 28 + 2×(12 pad + 32 logo) + 1 divider = 117; keep clear slack.
    // Height is independent of best-of — longer series only widen the score strip (SIM-472).
    const oneGame = chartLayoutForBestOf(1)
    const bo3 = chartLayoutForBestOf(3)
    const bo7 = chartLayoutForBestOf(7)
    assert.ok(oneGame.matchHeight >= 128)
    assert.equal(bo3.matchHeight, oneGame.matchHeight)
    assert.equal(bo7.matchHeight, oneGame.matchHeight)
  })
})

describe('parseBracketSlot grand finals', () => {
  it('maps GF-Mn to tree GF with round n', () => {
    assert.deepEqual(parseBracketSlot('GF-M1'), {
      tree: 'GF',
      round: 1,
      matchIndex: 1,
      bracketIndex: null,
    })
    assert.deepEqual(parseBracketSlot('B0-GF-M3'), {
      tree: 'GF',
      round: 3,
      matchIndex: 1,
      bracketIndex: 0,
    })
  })
})

describe('lossesByTeamIdFromEntries', () => {
  it('maps bracket_losses including zero and skips missing', () => {
    assert.deepEqual(
      lossesByTeamIdFromEntries([
        { team: { id: 10 }, bracket_losses: 0 },
        { team: { id: 11 }, bracket_losses: 2 },
        { team: { id: 12 } },
        { bracket_losses: 1 },
      ]),
      { 10: 0, 11: 2 },
    )
  })
})

describe('buildBracketSeries GF pair_losses (SIM-351)', () => {
  it('freezes per-series pair_losses onto the series node', () => {
    const [series] = buildBracketSeries([
      {
        bracket_slot: 'GF-M1',
        pair_losses: { 10: 1, 20: 2 },
        game: {
          id: 1,
          status: 'final',
          away_team: { id: 10, name: 'A' },
          home_team: { id: 20, name: 'B' },
        },
      },
    ])
    assert.deepEqual(series.pairLosses, { 10: 1, 20: 2 })
  })
})

describe('bracketTeamRowStyle standings bar (SIM-356)', () => {
  it('surfaces authored standings_bar on national-team bracket rows', () => {
    const nation = {
      id: 9,
      name: 'Japan',
      is_national: true,
      logo_path: 'logos/nations/Japan_bc002d_ffffff.png',
      color_primary: '#111111',
      color_secondary: '#222222',
      standings_bar: {
        bars: ['#FF00AA'],
        background: '#101010',
        text: '#F5E642',
      },
    }
    const standings = getBrandRowStyle(nation)
    const bracket = bracketTeamRowStyle(nation)
    assert.equal(bracket.color, '#F5E642')
    assert.equal(bracket.color, standings.color)
    assert.match(bracket.backgroundImage, /#FF00AA/)
    assert.equal(bracket.backgroundImage, standings.backgroundImage)
    assert.match(bracket.paddingLeft, /brand-bar-count/)
    assert.equal(bracketTeamRowStyle(null), undefined)
  })
})

describe('losers / middle tree layout (SIM-352)', () => {
  it('no longer forces compact columns for L / L1 / L2', () => {
    assert.equal(isCompactBracketTree('L'), false)
    assert.equal(isCompactBracketTree('L1'), false)
    assert.equal(isCompactBracketTree('L2'), false)
    assert.equal(isCompactBracketTree('W'), false)
  })

  it('maps 1:1 drop-in and 2:1 consolidation feeders', () => {
    assert.deepEqual(feederMatchIndexes(1, 2, 2), [1])
    assert.deepEqual(feederMatchIndexes(2, 2, 2), [2])
    assert.deepEqual(feederMatchIndexes(1, 4, 2), [1, 2])
    assert.deepEqual(feederMatchIndexes(2, 4, 2), [3, 4])
  })

  it('layouts a standard losers pattern [2,2,1,1] as a converging tree', () => {
    const series = seriesSlots('L', [2, 2, 1, 1])
    const layout = layoutBracketTree(series, { matchHeight: 40 })
    assert.equal(layout.layoutMode, 'tree')
    assert.equal(treeLayoutHasOverlap(layout), false)

    const tops = Object.fromEntries(
      layout.rounds.map(({ round, nodes }) => [round, nodes.map((node) => node.top)]),
    )
    // R1 stacked; R2 aligned 1:1; R3/R4 centered on the pair.
    assert.deepEqual(tops[1], [0, 40])
    assert.deepEqual(tops[2], [0, 40])
    assert.deepEqual(tops[3], [20])
    assert.deepEqual(tops[4], [20])

    const paths = bracketConnectorPaths(layout)
    assert.equal(paths.length, 4)
    // Two 1:1 lines (R1→R2), one fork (R2→R3), one 1:1 (R3→R4).
    assert.equal(paths.filter((path) => path.includes(' V ')).length, 1)
  })

  it('layouts middle-bracket [4,4,2,2,1,1] without overlap', () => {
    const series = seriesSlots('L1', [4, 4, 2, 2, 1, 1])
    const layout = layoutBracketPreferred(series, { matchHeight: 40 })
    assert.equal(layout.layoutMode, 'tree')
    assert.equal(layout.fellBackFromTree, undefined)
    assert.equal(treeLayoutHasOverlap(layout), false)

    const r2 = layout.rounds.find((entry) => entry.round === 2)
    assert.deepEqual(
      r2.nodes.map((node) => node.top),
      [0, 40, 80, 120],
    )
    const r3 = layout.rounds.find((entry) => entry.round === 3)
    assert.deepEqual(
      r3.nodes.map((node) => node.top),
      [20, 100],
    )
  })

  it('keeps winners halving geometry and adjacent connectors', () => {
    const series = seriesSlots('W', [4, 2, 1])
    const layout = layoutBracketTree(series, { matchHeight: 40 })
    assert.deepEqual(
      layout.rounds.map(({ nodes }) => nodes.map((node) => node.top)),
      [[0, 40, 80, 120], [20, 100], [60]],
    )
    const paths = bracketConnectorPaths(layout)
    assert.equal(paths.length, 3)
    // Parent 1 forks children 1+2 (adjacent), not 1+4 (fold).
    assert.match(paths[0], /M \d+ 20 H \d+ V 60/)
  })

  it('falls back to columns when a round grows mid-bracket', () => {
    // L2-style expansion: more live matches arrive than the prior round held.
    // No R3 → Option C collapse does not apply; still falls back to columns.
    const series = [
      ...seriesSlots('L2', [1]),
      { slot: 'L2-R2-M1', tree: 'L2', round: 2, matchIndex: 1 },
      { slot: 'L2-R2-M2', tree: 'L2', round: 2, matchIndex: 2 },
      { slot: 'L2-R2-M3', tree: 'L2', round: 2, matchIndex: 3 },
    ]
    assert.equal(shouldCollapseL2OpeningRounds(series), false)
    const treeOnly = layoutBracketTree(series, { matchHeight: 40 })
    assert.equal(treeLayoutIsFeasible(treeOnly), false)

    const preferred = layoutBracketPreferred(series, { matchHeight: 40, nodeGap: 12 })
    assert.equal(preferred.layoutMode, 'columns')
    assert.equal(preferred.fellBackFromTree, true)
    assert.equal(treeLayoutHasOverlap(preferred), false)
  })
})

describe('L2 opening column collapse (SIM-428 Option C)', () => {
  it('collapses only when L2 has rounds 1, 2, and 3', () => {
    assert.equal(shouldCollapseL2OpeningRounds(seriesSlots('L2', [1, 1, 1])), true)
    assert.equal(shouldCollapseL2OpeningRounds(seriesSlots('L2', [1, 1])), false)
    assert.equal(shouldCollapseL2OpeningRounds(seriesSlots('L1', [1, 1, 1])), false)
    assert.equal(shouldCollapseL2OpeningRounds(seriesSlots('L', [2, 2, 1])), false)
    const withPlayIn = [
      { slot: 'L2-R0-M1', tree: 'L2', round: 0, matchIndex: 1 },
      ...seriesSlots('L2', [1, 1, 1]),
    ]
    assert.equal(shouldCollapseL2OpeningRounds(withPlayIn), false)
    assert.equal(roundLabel(0, { tree: 'L2' }), 'Losers Play-In')
    assert.equal(parseBracketSlot('L2-R0-M1').round, 0)
  })

  it('labels the shared opening column as Losers Rounds 1–2', () => {
    assert.equal(collapsedL2OpeningLabel(), 'Losers Rounds 1–2')
    assert.equal(
      collapsedL2OpeningLabel({ apiLabelR1: 'Opening A', apiLabelR2: 'Opening B' }),
      'Opening A · Opening B',
    )
  })

  it('stacks 8-team style L2 [1,1,1,1,1] R1+R2 into one visual column into R3', () => {
    const series = seriesSlots('L2', [1, 1, 1, 1, 1])
    const layout = layoutBracketPreferred(series, { matchHeight: 40, nodeGap: 8 })
    assert.equal(layout.collapsedL2Opening, true)
    assert.equal(layout.rounds.length, 4) // opening + R3 + R4 + R5
    assert.deepEqual(layout.rounds[0].collapsedRounds, [1, 2])
    assert.equal(layout.rounds[0].nodes.length, 2)
    assert.equal(layout.rounds[0].nodes[0].round, 1)
    assert.equal(layout.rounds[0].nodes[1].round, 2)
    assert.deepEqual(
      layout.rounds[0].nodes.map((node) => node.top),
      [0, 48],
    )
    assert.equal(layout.rounds[1].round, 3)
    assert.equal(layout.rounds[1].nodes[0].top, 24) // centered between R1 and R2

    const paths = bracketConnectorPaths(layout)
    // Opening fork R1+R2 → R3, then 1:1 R3→R4, R4→R5.
    assert.equal(paths.length, 3)
    assert.ok(paths[0].includes(' V '))
  })

  it('interleaves 16-team style L2 opening pairs before the R3 merge', () => {
    const series = seriesSlots('L2', [2, 2, 2, 2, 2, 1, 1, 1])
    const layout = layoutBracketPreferred(series, { matchHeight: 40, nodeGap: 0 })
    assert.equal(layout.collapsedL2Opening, true)
    assert.equal(layout.rounds[0].nodes.length, 4)
    assert.deepEqual(
      layout.rounds[0].nodes.map((node) => `${node.round}-${node.matchIndex}`),
      ['1-1', '2-1', '1-2', '2-2'],
    )
    assert.equal(layout.rounds[1].round, 3)
    assert.equal(layout.rounds[1].nodes.length, 2)
    const paths = bracketConnectorPaths(layout)
    // Two opening forks into R3-M1/M2.
    assert.equal(paths.filter((path) => path.includes(' V ') && path.includes(' H ')).length >= 2, true)
  })
})
