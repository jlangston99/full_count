/*
 * SIM-263 — broadsheet cascade regression.
 * Ensures review surfaces stay on paper/ink tokens instead of leftover dark/cyan chrome.
 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const srcRoot = path.resolve(here, '..')

const CASCADE_TARGETS = [
  'pages/TeamDetail.jsx',
  'pages/Player.jsx',
  'pages/PlayerSkillsEdit.jsx',
  'pages/GameDetail.jsx',
  'pages/LeagueDetail.jsx',
  'pages/Tournament.jsx',
  'pages/YearInReview.jsx',
  'pages/YearlyReport.jsx',
  'pages/Yearbook.jsx',
  'components/BoxScore.jsx',
  'components/BracketView.jsx',
  'components/EntrantGrid.jsx',
  'components/PoolStandings.jsx',
  'components/RaceStandings.jsx',
  'components/Linescore.jsx',
  'components/GameLog.jsx',
  'components/SeriesView.jsx',
  'components/EloHistoryChart.jsx',
  'components/WinsByGameChart.jsx',
  'components/SkillsTimelineChart.jsx',
  'components/SeasonTimelineChart.jsx',
  'components/SkillsBar.jsx',
  'components/AdvancementMarkers.jsx',
  'components/TournamentBerthsPanel.jsx',
  'components/DataTable.jsx',
  'components/TeamMark.jsx',
  'components/LeagueMark.jsx',
  'components/MatchupMark.jsx',
]

/** Dark-first-app / cyan chrome that must not reappear on cascade targets. */
const FORBIDDEN = [
  /\bslate-\d+/,
  /\bcyan-\d+/,
  /\bemerald-\d+/,
  /\bsky-\d+/,
  /bg-slate-/,
  /text-cyan-/,
  /hover:text-cyan-/,
  /#22d3ee/i,
  /rgba\(148,\s*163,\s*184/,
]

describe('broadsheet cascade (SIM-263)', () => {
  for (const rel of CASCADE_TARGETS) {
    it(`${rel} has no leftover dark/cyan utility chrome`, () => {
      const source = fs.readFileSync(path.join(srcRoot, rel), 'utf8')
      for (const pattern of FORBIDDEN) {
        const match = source.match(pattern)
        assert.equal(
          match,
          null,
          `${rel} still contains forbidden pattern ${pattern}: ${match?.[0] ?? ''}`,
        )
      }
    })
  }

  it('index.css still exposes paper/ink broadsheet tokens', () => {
    const css = fs.readFileSync(path.join(srcRoot, 'index.css'), 'utf8')
    for (const token of ['--paper:', '--ink:', '--rule:', '--link:', '--accent:', '--teal:', '--navy:']) {
      assert.match(css, new RegExp(token.replace(':', '\\s*:')))
    }
  })
})
