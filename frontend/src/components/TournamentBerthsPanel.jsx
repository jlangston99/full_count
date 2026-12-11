/*
 * FILE GUIDE — TournamentBerthsPanel.jsx
 * What this is: Assign teams to qualifier berths for upcoming tournaments.
 * What the user sees: Berth table with team dropdowns per qualifying spot.
 * Club events (GAC) list clubs — league-table berths list that league only.
 * API endpoints: PATCH /api/qualifiers/:id
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import DataTable from './DataTable.jsx'
import LeagueMark from './LeagueMark.jsx'
import PillBadge from './PillBadge.jsx'
import TeamMark from './TeamMark.jsx'
import TournamentMark from './TournamentMark.jsx'
import { patchJson, useJson } from '../lib/api.js'
import { teamsForBerthAssignment } from '../lib/berthAssignment.js'
import { berthSourceKind } from '../lib/berthSource.js'
import { teamName } from '../lib/format.js'

function berthTeamOptionLabel(team) {
  const name = teamName(team)
  if (team.abbreviation && name && !name.includes(team.abbreviation)) {
    return `${team.abbreviation} · ${name}`
  }
  return name
}

/**
 * React component: Assign Berth Team Control.
 */
function AssignBerthTeamControl({ row, teams, fallbackTargetSource = null, onAssigned, label = 'Assign' }) {
  const [teamId, setTeamId] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const choices = useMemo(
    () => teamsForBerthAssignment(row, teams, fallbackTargetSource),
    [row, teams, fallbackTargetSource],
  )

  async function handleAssign() {
    if (!teamId) {
      return
    }
    setSaving(true)
    setError('')
    try {
      await patchJson(`/api/qualifiers/${row.id}`, { team_id: Number(teamId) })
      onAssigned?.()
    } catch (assignError) {
      setError(assignError.message || 'Assignment failed.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="flex min-w-0 flex-col gap-1">
      <div className="flex flex-nowrap items-center gap-2">
        <select
          value={teamId}
          onChange={(event) => setTeamId(event.target.value)}
          disabled={saving}
          className="min-w-[10rem] w-[12rem] shrink-0 border border-rule bg-paper-raised px-2 py-1 text-xs text-ink"
        >
          <option value="">Select team…</option>
          {choices.map((team) => (
            <option key={team.id} value={team.id}>
              {berthTeamOptionLabel(team)}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={handleAssign}
          disabled={!teamId || saving}
          className="shrink-0 border border-link/40 bg-accent-soft px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.16em] text-link disabled:opacity-50"
        >
          {saving ? 'Saving…' : label}
        </button>
      </div>
      {error ? <span className="text-xs text-danger">{error}</span> : null}
    </div>
  )
}

/**
 * React component: Target Tournament Cell.
 */
function TargetTournamentCell({ row }) {
  if (row.target_tournament_id) {
    return (
      <Link to={`/tournaments/${row.target_tournament_id}#berths`} className="font-semibold text-link hover:text-link-hover">
        {row.target_tournament_name || `Tournament ${row.target_tournament_id}`}
        {row.is_next_edition ? <span className="ml-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-link">Next edition</span> : null}
      </Link>
    )
  }
  if (row.pending_next_edition || row.is_next_edition) {
    return row.target_tournament_name || `Next edition of ${row.target_series_name || 'tournament'}`
  }
  return row.target_tournament_name || `Pending tournament (${row.target_season})`
}

/**
 * React component: Source Cell.
 */
function berthTeams(row) {
  if (Array.isArray(row?.assigned_teams) && row.assigned_teams.length) {
    return row.assigned_teams
  }
  return row?.assigned_team ? [row.assigned_team] : []
}

function BerthTeamMarks({ teams, isNational }) {
  return (
    <div className="flex flex-nowrap items-center gap-x-3 overflow-x-auto">
      {teams.map((team) => (
        <TeamMark
          key={team.id}
          team={{
            ...team,
            is_national: team.is_national ?? isNational,
          }}
          size="xs"
          showName
          link
        />
      ))}
    </div>
  )
}

function SourceCell({ row }) {
  // Prefer an actual tournament logo. Many tournament berths have no
  // tournament-logo asset, so fall back to the inferred source league mark.
  const sourceKind = berthSourceKind(row)
  if (sourceKind === 'tournament') {
    return <TournamentMark tournament={row.source_tournament} size="xs" showName link />
  }
  if (sourceKind === 'league') {
    return <LeagueMark league={row.source_league} size="xs" showName link />
  }
  if (sourceKind === 'tournament_link') {
    return (
      <Link to={`/tournaments/${row.source_tournament_id}`} className="text-link hover:text-link-hover">
        {row.source_tournament_name || `Tournament ${row.source_tournament_id}`}
      </Link>
    )
  }
  return row.source_league_name || 'Open berth'
}

/**
 * Build Berth Columns.
 */
export function buildBerthColumns({ showTarget = true, showSource = true, teams, fallbackTargetSource = null, onAssigned } = {}) {
  const columns = []
  if (showTarget) {
    columns.push({
      key: 'target',
      header: 'Into tournament',
      render: (row) => <TargetTournamentCell row={row} />,
    })
  }
  if (showSource) {
    columns.push({
      key: 'source',
      header: 'Source',
      render: (row) => <SourceCell row={row} />,
    })
  }
  columns.push(
    {
      key: 'qualifier_type',
      header: 'Type',
      cellClassName: 'whitespace-nowrap',
      render: (row) => (
        <div className="space-y-0.5">
          <PillBadge value={row.qualifier_type} tone="accent" />
          {row.recipe_label ? <p className="text-[10px] uppercase tracking-[0.14em] text-ink-faint">{row.recipe_label}</p> : null}
        </div>
      ),
    },
    { key: 'spots', header: 'Spots', cellClassName: 'whitespace-nowrap tabular-nums' },
    {
      key: 'assigned_team',
      header: 'Team',
      headerClassName: 'min-w-[16rem]',
      cellClassName: 'min-w-[16rem]',
      render: (row) => {
        const filled = row.fill_state === 'in' || row.fill_state === 'backfilled'
        const filledTeams = berthTeams(row)
        const isNational = row.target_team_source === 'national'
        if (!filled || !filledTeams.length) {
          return (
            <div className="space-y-1">
              {filled ? null : <span className="block text-[11px] leading-tight text-ink-muted">Waiting on source</span>}
              <AssignBerthTeamControl row={row} teams={teams} fallbackTargetSource={fallbackTargetSource} onAssigned={onAssigned} />
            </div>
          )
        }
        return (
          <div className="space-y-1">
            <BerthTeamMarks teams={filledTeams} isNational={isNational} />
            {row.auto_assigned && filledTeams.length === 1 ? (
              <AssignBerthTeamControl row={row} teams={teams} fallbackTargetSource={fallbackTargetSource} onAssigned={onAssigned} label="Override" />
            ) : null}
          </div>
        )
      },
    },
    {
      key: 'fill_state',
      header: 'Field',
      cellClassName: 'whitespace-nowrap',
      render: (row) => <PillBadge value={row.fill_state || 'pending'} />,
    },
    {
      key: 'status',
      header: 'Status',
      cellClassName: 'whitespace-nowrap',
      render: (row) => <PillBadge value={row.status} />,
    },
    {
      key: 'notes',
      header: 'Notes',
      headerClassName: 'max-w-[12rem]',
      cellClassName: 'max-w-[12rem]',
      render: (row) => (
        <p className="text-xs leading-snug text-ink-muted break-words whitespace-normal">{row.notes || '—'}</p>
      ),
    },
  )
  return columns
}

/**
 * React component: Tournament Berths Table.
 */
export default function TournamentBerthsTable({
  rows = [],
  teams = null,
  fallbackTargetSource = null,
  onAssigned,
  emptyText = 'No berths found.',
  showTarget = true,
  showSource = true,
}) {
  const picker = useJson('/api/teams/picker?include_national=1', { enabled: teams == null })
  const teamList = teams ?? picker.data ?? []
  const columns = useMemo(
    () => buildBerthColumns({ showTarget, showSource, teams: teamList, fallbackTargetSource, onAssigned }),
    [showTarget, showSource, teamList, fallbackTargetSource, onAssigned],
  )

  return <DataTable rows={rows} emptyText={emptyText} columns={columns} />
}
