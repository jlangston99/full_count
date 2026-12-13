/*
 * FILE GUIDE — BoxScore.jsx
 * What this is: Full batting and pitching lines for one game.
 * What the user sees: Traditional box score tables for both teams.
 * API endpoints: None; uses /api/games/:id data
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import DataTable from './DataTable.jsx'
import TeamMark from './TeamMark.jsx'
import AbbreviationTips from './AbbreviationTips.jsx'
import { EmptyState } from './AppSection.jsx'
import { formatDecimal, getBrandPanelStyle } from '../lib/format.js'
import {
  BOX_SCORE_BATTING_ABBR_TIPS,
  BOX_SCORE_PITCHING_ABBR_TIPS,
  RESULTS_TIPS,
} from '../lib/gameplayFieldTips.js'

/**
 * React component: Team Box.
 */
function TeamBox({ team, lines }) {
  const battingRows = lines?.batters || []
  const pitchingRows = lines?.pitchers || []

  return (
    <div className="space-y-4 border border-rule bg-paper-deep p-4" style={getBrandPanelStyle(team)}>
      <TeamMark team={team} size="sm" showName link brandLabel={false} labelClassName="text-base font-semibold text-ink" />

      <div className="space-y-3">
        <div>
          <p className="mb-2 text-xs font-semibold uppercase tracking-[0.22em] text-ink-muted">
            Batting
          </p>
          <AbbreviationTips items={BOX_SCORE_BATTING_ABBR_TIPS} className="mb-2" />
          <DataTable
            rows={battingRows}
            emptyText="No batting lines recorded."
            columns={[
              {
                key: 'batting_order',
                header: '#',
                render: (row) => (row.batting_order ? String(row.batting_order) : '—'),
              },
              {
                key: 'defensive_position',
                header: 'Pos',
                render: (row) => row.defensive_position || '—',
              },
              {
                key: 'player_name',
                header: 'Player',
                render: (row) =>
                  row.player_id ? (
                    <Link to={`/players/${row.player_id}`} className="font-semibold text-link hover:text-link-hover">
                      {row.player_name || 'Unknown'}
                    </Link>
                  ) : (
                    row.player_name || 'Unknown'
                  ),
              },
              { key: 'ab', header: 'AB' },
              { key: 'r', header: 'R' },
              { key: 'h', header: 'H' },
              { key: 'doubles', header: '2B', title: RESULTS_TIPS.twoB, tip: RESULTS_TIPS.twoB },
              { key: 'triples', header: '3B', title: RESULTS_TIPS.threeB, tip: RESULTS_TIPS.threeB },
              { key: 'hr', header: 'HR' },
              { key: 'rbi', header: 'RBI' },
              { key: 'bb', header: 'BB' },
              { key: 'so', header: 'SO' },
              { key: 'hbp', header: 'HBP', title: RESULTS_TIPS.hbp, tip: RESULTS_TIPS.hbp },
              { key: 'sf', header: 'SF', title: RESULTS_TIPS.sf, tip: RESULTS_TIPS.sf },
              { key: 'gdp', header: 'GIDP', title: RESULTS_TIPS.gidp, tip: RESULTS_TIPS.gidp },
              { key: 'ph', header: 'PH', title: RESULTS_TIPS.ph, tip: RESULTS_TIPS.ph },
              { key: 'errors', header: 'E' },
              { key: 'sb', header: 'SB' },
              { key: 'cs', header: 'CS', title: RESULTS_TIPS.cs, tip: RESULTS_TIPS.cs },
              {
                key: 'avg',
                header: 'AVG',
                render: (row) => formatDecimal(row.avg, 3),
              },
            ]}
          />
        </div>

        <div>
          <p className="mb-2 text-xs font-semibold uppercase tracking-[0.22em] text-ink-muted">
            Pitching
          </p>
          <AbbreviationTips items={BOX_SCORE_PITCHING_ABBR_TIPS} className="mb-2" />
          <DataTable
            rows={pitchingRows}
            emptyText="No pitching lines recorded."
            columns={[
              {
                key: 'player_name',
                header: 'Pitcher',
                render: (row) =>
                  row.player_id ? (
                    <Link to={`/players/${row.player_id}`} className="font-semibold text-link hover:text-link-hover">
                      {row.player_name || 'Unknown'}
                    </Link>
                  ) : (
                    row.player_name || 'Unknown'
                  ),
              },
              {
                key: 'entered_inning',
                header: 'Inn',
                title: RESULTS_TIPS.inn,
                tip: RESULTS_TIPS.inn,
                render: (row) => (row.entered_inning ? String(row.entered_inning) : '—'),
              },
              {
                key: 'decision',
                header: 'Marks',
                title: RESULTS_TIPS.decision,
                tip: RESULTS_TIPS.decision,
                render: (row) => {
                  const marks = []
                  if (row.w) marks.push('W')
                  if (row.l) marks.push('L')
                  if (row.sv) marks.push('SV')
                  if (row.hld) marks.push('HLD')
                  if (row.bs) marks.push('BS')
                  if (row.cg) marks.push('CG')
                  if (row.sho) marks.push('SHO')
                  if (row.qs) marks.push('QS')
                  if (row.gf) marks.push('GF')
                  return marks.join('/') || '—'
                },
              },
              { key: 'ip', header: 'IP', render: (row) => formatDecimal(row.ip, 1) },
              { key: 'h', header: 'H' },
              { key: 'er', header: 'ER', title: RESULTS_TIPS.er, tip: RESULTS_TIPS.er },
              { key: 'bb', header: 'BB' },
              { key: 'so', header: 'SO' },
              { key: 'hr_allowed', header: 'HR' },
              { key: 'irs', header: 'IRS', title: RESULTS_TIPS.irs, tip: RESULTS_TIPS.irs },
              {
                key: 'era',
                header: 'ERA',
                render: (row) => formatDecimal(row.era, 2),
              },
            ]}
          />
        </div>
      </div>
    </div>
  )
}

/**
 * React component: Box Score.
 */
function BoxScore({ boxScore, homeTeam, awayTeam, notes = [] }) {
  if (!boxScore || (!homeTeam?.id && !awayTeam?.id)) {
    return <EmptyState title="Box score unavailable" description="This game has no recorded player lines yet." />
  }

  const callUps = Array.isArray(notes) ? notes.filter(Boolean) : []

  return (
    <div className="space-y-4">
      {callUps.length > 0 ? (
        <div className="border border-rule bg-paper-deep p-4">
          <p className="mb-2 text-xs font-semibold uppercase tracking-[0.22em] text-ink-muted">
            National team
          </p>
          <ul className="space-y-1 text-sm text-ink">
            {callUps.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="grid gap-4 xl:grid-cols-2">
        <TeamBox team={awayTeam} lines={boxScore[String(awayTeam?.id)] || boxScore[awayTeam?.id] || {}} />
        <TeamBox team={homeTeam} lines={boxScore[String(homeTeam?.id)] || boxScore[homeTeam?.id] || {}} />
      </div>
    </div>
  )
}

export default BoxScore
