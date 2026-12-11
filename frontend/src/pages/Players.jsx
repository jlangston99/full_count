/*
 * FILE GUIDE — Players.jsx
 * What this is: Player List with status, nation, position, age, Hall of Fame, and retired number.
 * What the user sees: One directory. Amateurs and free agents are statuses, not separate nav links.
 * API endpoints: GET /api/players, /api/players/amateurs, /api/players/free-agents, /api/nations, /api/hof
 */
// --- Section: Imports ---
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EditButton from '../components/EditButton.jsx'
import TeamMark from '../components/TeamMark.jsx'
import {
  LIST_ABBR_COLUMN,
  LIST_CITY_COLUMN,
  LIST_COUNTRY_COLUMN,
  LIST_LEAGUE_COLUMN,
  LIST_REGION_COLUMN,
} from '../lib/listColumns.jsx'
import { getJson, useJson } from '../lib/api.js'
import { formatDecimal } from '../lib/format.js'
import {
  PLAYER_POSITIONS,
  PLAYER_STATUSES,
  applyPlayerDirectoryFilters,
  filtersFromSearch,
  hofIdSet,
  loadRetiredNumberPlayerIds,
  normalizeDirectoryRow,
  playerListPath,
  retiredNumberNeedsLoad,
  rowsFromPlayerPayload,
  searchFromFilters,
} from '../lib/playerDirectory.js'

/**
 * Player directory with season stats table.
 */
const filterControlClass =
  'min-w-[8rem] rounded-xl border border-rule bg-paper px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-ink'

function Players() {
  const [searchParams, setSearchParams] = useSearchParams()
  const filters = filtersFromSearch(searchParams)
  const listPath = playerListPath(filters)
  const seasonState = useJson('/api/season/state')
  const nations = useJson('/api/nations')
  const hof = useJson('/api/hof')
  const players = useJson(listPath, { deps: [listPath] })
  const [retiredIds, setRetiredIds] = useState(null)
  const [retiredError, setRetiredError] = useState(null)
  const needsRetired = retiredNumberNeedsLoad(filters)

  useEffect(() => {
    if (!needsRetired) {
      return undefined
    }
    let cancelled = false
    setRetiredError(null)
    loadRetiredNumberPlayerIds(getJson)
      .then((ids) => {
        if (!cancelled) setRetiredIds(ids)
      })
      .catch((error) => {
        if (!cancelled) setRetiredError(error?.message || 'Could not load retired numbers.')
      })
    return () => {
      cancelled = true
    }
  }, [needsRetired])

  function updateFilters(patch) {
    const next = { ...filters, ...patch }
    setSearchParams(searchFromFilters(next), { replace: true })
  }

  const hofIds = useMemo(() => hofIdSet(hof.data), [hof.data])
  const rows = useMemo(() => {
    const directory = rowsFromPlayerPayload(players.data).map((row) => normalizeDirectoryRow(row))
    const byId = new Map(directory.map((row) => [row.id, row]))
    if (filters.hof === 'yes' || filters.status === 'retired') {
      for (const item of hof.data?.inductees || []) {
        if (item?.player_id == null || byId.has(item.player_id)) continue
        byId.set(
          item.player_id,
          normalizeDirectoryRow({
            id: item.player_id,
            name: item.player_name,
            position: item.position,
            player_status: 'retired',
            retired_season: item.retired_season,
            is_active: false,
          }),
        )
      }
    }
    if (needsRetired && !retiredIds) {
      return []
    }
    return applyPlayerDirectoryFilters([...byId.values()], filters, { hofIds, retiredIds })
  }, [players.data, filters, hof.data, hofIds, retiredIds, needsRetired])

  const season = seasonState.data?.season ?? rows[0]?.season_stats?.season
  const nationOptions = [...(nations.data || [])].sort((a, b) =>
    String(a.name || '').localeCompare(String(b.name || '')),
  )

  if ((players.loading || nations.loading) && !players.data) {
    return <LoadingState label="Loading player directory..." />
  }

  if (players.error || nations.error) {
    return (
      <ErrorState
        error={players.error || nations.error}
        onRetry={() => [players, nations, hof].forEach((query) => query.reload())}
      />
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Player Directory"
        title="Player List"
        subtitle={`Current season ${season ?? '—'} — status, nation, position, age, Hall of Fame, and retired number.`}
        meta={[
          { label: 'Season', value: season != null ? String(season) : '—', tone: 'accent' },
          { label: 'Listed', value: String(rows.length) },
        ]}
        actions={
          <Link to="/history" className="rounded-xl border border-slate-700 px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-slate-100">
            Past seasons →
          </Link>
        }
      />

      <Panel
        title="Player List"
        subtitle="Status includes pro, amateur, and free agent. Age is a min and max. Hall of Fame and retired number narrow the same list."
      >
        <div className="mb-4 flex flex-wrap gap-3">
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
            Status
            <select
              aria-label="Status"
              value={filters.status}
              onChange={(event) => updateFilters({ status: event.target.value })}
              className={filterControlClass}
            >
              {PLAYER_STATUSES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
            Nation
            <select
              aria-label="Nation"
              value={filters.nationId}
              onChange={(event) => updateFilters({ nationId: event.target.value })}
              className={filterControlClass}
            >
              <option value="">All nations</option>
              {nationOptions.map((nation) => (
                <option key={nation.id} value={String(nation.id)}>
                  {nation.name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
            Position
            <select
              aria-label="Position"
              value={filters.position}
              onChange={(event) => updateFilters({ position: event.target.value })}
              className={filterControlClass}
            >
              <option value="">All positions</option>
              {PLAYER_POSITIONS.map((position) => (
                <option key={position} value={position}>
                  {position}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
            Min age
            <input
              aria-label="Min age"
              type="number"
              min="15"
              max="80"
              value={filters.minAge}
              onChange={(event) => updateFilters({ minAge: event.target.value })}
              className={filterControlClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
            Max age
            <input
              aria-label="Max age"
              type="number"
              min="15"
              max="80"
              value={filters.maxAge}
              onChange={(event) => updateFilters({ maxAge: event.target.value })}
              className={filterControlClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
            Hall of Fame
            <select
              aria-label="Hall of Fame"
              value={filters.hof}
              onChange={(event) => updateFilters({ hof: event.target.value })}
              className={filterControlClass}
            >
              <option value="">Any</option>
              <option value="yes">Yes</option>
              <option value="no">No</option>
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
            Retired number
            <select
              aria-label="Retired number"
              value={filters.retiredNumber}
              onChange={(event) => updateFilters({ retiredNumber: event.target.value })}
              className={filterControlClass}
            >
              <option value="">Any</option>
              <option value="yes">Yes</option>
              <option value="no">No</option>
            </select>
          </label>
        </div>
        {retiredError ? <p className="mb-3 text-sm text-danger">{retiredError}</p> : null}
        {needsRetired && !retiredIds && !retiredError ? (
          <p className="mb-3 text-sm text-ink-muted">Loading retired numbers…</p>
        ) : null}
        <DataTable
          rows={rows}
          emptyText="No players found."
          filterPlaceholder="Filter players..."
          filterKeys={['name', 'position', 'team_name', 'league_name', 'abbreviation', 'city', 'country']}
          sortable
          defaultSort={{ key: 'ops_plus', direction: 'desc' }}
          columns={[
            {
              key: 'name',
              header: 'Player',
              render: (row) => (
                <Link to={`/players/${row.id}`} className="font-semibold text-cyan-200 hover:text-cyan-100">
                  {row.name}
                </Link>
              ),
            },
            {
              key: 'player_status',
              header: 'Status',
              render: (row) =>
                PLAYER_STATUSES.find((item) => item.value === row.player_status)?.label || row.player_status || 'Pro',
            },
            {
              key: 'position',
              header: 'Pos',
              render: (row) =>
                row.is_two_way ? (
                  <span title="Two-way player">
                    {row.position} <span className="text-[10px] uppercase tracking-wide text-ink-muted">TW</span>
                  </span>
                ) : (
                  row.position
                ),
            },
            LIST_ABBR_COLUMN,
            {
              key: 'team',
              header: 'Team',
              render: (row) => (row.team_id ? <TeamMark team={row} size="xs" showName link /> : 'FA'),
            },
            LIST_CITY_COLUMN,
            LIST_REGION_COLUMN,
            LIST_COUNTRY_COLUMN,
            LIST_LEAGUE_COLUMN,
            { key: 'age', header: 'Age' },
            {
              key: 'pa',
              header: 'PA',
              sortAccessor: (row) => row.season_stats?.pa ?? 0,
              render: (row) => row.season_stats?.pa ?? '—',
            },
            {
              key: 'avg',
              header: 'AVG',
              sortAccessor: (row) => row.season_stats?.avg ?? 0,
              render: (row) => formatDecimal(row.season_stats?.avg, 3),
            },
            {
              key: 'hr',
              header: 'HR',
              sortAccessor: (row) => row.season_stats?.hr ?? 0,
              render: (row) => row.season_stats?.hr ?? '—',
            },
            {
              key: 'ops_plus',
              header: 'OPS+',
              sortAccessor: (row) => row.season_stats?.ops_plus ?? 0,
              render: (row) => row.season_stats?.ops_plus ?? '—',
            },
            {
              key: 'era',
              header: 'ERA',
              sortAccessor: (row) => row.season_stats?.era ?? 99,
              render: (row) => (row.season_stats?.ip ? formatDecimal(row.season_stats?.era, 2) : '—'),
            },
            {
              key: 'actions',
              header: '',
              render: (row) => <EditButton to={`/players/${row.id}/edit`} compact />,
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default Players
