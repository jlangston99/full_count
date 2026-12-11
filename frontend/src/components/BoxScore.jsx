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
import { EmptyState } from './AppSection.jsx'
import { formatDecimal, getBrandPanelStyle } from '../lib/format.js'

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
              { key: 'doubles', header: '2B' },
              { key: 'triples', header: '3B' },
              { key: 'hr', header: 'HR' },
              { key: 'rbi', header: 'RBI' },
              { key: 'bb', header: 'BB' },
              { key: 'so', header: 'SO' },
              { key: 'hbp', header: 'HBP' },
              { key: 'sf', header: 'SF' },
              { key: 'gdp', header: 'GIDP' },
              { key: 'ph', header: 'PH' },
              { key: 'errors', header: 'E' },
              { key: 'sb', header: 'SB' },
              { key: 'cs', header: 'CS' },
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
                render: (row) => (row.entered_inning ? String(row.entered_inning) : '—'),
              },
              {
                key: 'decision',
                header: '',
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
              { key: 'er', header: 'ER' },
              { key: 'bb', header: 'BB' },
              { key: 'so', header: 'SO' },
              { key: 'hr_allowed', header: 'HR' },
              { key: 'irs', header: 'IRS' },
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
