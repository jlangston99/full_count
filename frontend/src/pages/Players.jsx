/*
 * FILE GUIDE — Players.jsx
 * What this is: Player List with name/location search, dual-nation filters, All,
 *   and On club roster / Retired toggles.
 * What the user sees: One directory. Dedicated Amateur and Free Agent pages stay.
 * API endpoints: GET /api/players/directory, /api/nations, /api/season/state
 */
// --- Section: Imports ---
import { useEffect, useMemo, useRef, useState } from 'react'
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
import { useJson } from '../lib/api.js'
import { formatDecimal } from '../lib/format.js'
import {
  DIRECTORY_PAGE_SIZE,
  PLAYER_POSITIONS,
  PLAYER_SEARCH_DEBOUNCE_MS,
  PLAYER_STATUSES,
  directoryPool,
  directoryTotal,
  filtersFromSearch,
  normalizeDirectoryRow,
  playerListPath,
  playerListShowsFullPageLoading,
  rowsFromPlayerPayload,
  searchFromFilters,
} from '../lib/playerDirectory.js'

const filterControlClass =
  'min-w-[8rem] rounded-xl border border-rule bg-paper px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-ink'

function missingStat(value) {
  return value == null || value === ''
}

function statText(row, key, digits) {
  const value = row.season_stats?.[key]
  if (missingStat(value)) return '—'
  return digits == null ? String(value) : formatDecimal(value, digits)
}

function Players() {
  const [searchParams, setSearchParams] = useSearchParams()
  const filters = filtersFromSearch(searchParams)
  const [searchDraft, setSearchDraft] = useState(filters.q)
  const [locationDraft, setLocationDraft] = useState(filters.location)
  const [debouncedSearch, setDebouncedSearch] = useState({ q: filters.q, location: filters.location })
  const searchFocused = useRef(false)
  const locationFocused = useRef(false)
  const [lastDirectory, setLastDirectory] = useState(null)
  const listPath = playerListPath({
    ...filters,
    q: debouncedSearch.q,
    location: debouncedSearch.location,
  })
  const seasonState = useJson('/api/season/state')
  const nations = useJson('/api/nations')
  const players = useJson(listPath, { deps: [listPath] })

  useEffect(() => {
    if (!searchFocused.current) setSearchDraft(filters.q)
  }, [filters.q])

  useEffect(() => {
    if (!locationFocused.current) setLocationDraft(filters.location)
  }, [filters.location])

  useEffect(() => {
    if (searchDraft === debouncedSearch.q && locationDraft === debouncedSearch.location) {
      return undefined
    }
    const timer = window.setTimeout(() => {
      setDebouncedSearch({ q: searchDraft, location: locationDraft })
      setSearchParams((prev) => {
        const current = filtersFromSearch(prev)
        if (current.q === searchDraft && current.location === locationDraft) return prev
        return searchFromFilters({
          ...current,
          q: searchDraft,
          location: locationDraft,
          page: 1,
        })
      }, { replace: true })
    }, PLAYER_SEARCH_DEBOUNCE_MS)
    return () => window.clearTimeout(timer)
  }, [searchDraft, locationDraft, debouncedSearch.q, debouncedSearch.location, setSearchParams])

  if (players.data && players.data !== lastDirectory) {
    setLastDirectory(players.data)
  }

  function updateFilters(patch) {
    const next = { ...filters, q: searchDraft, location: locationDraft, ...patch }
    if (!Object.prototype.hasOwnProperty.call(patch, 'page')) {
      next.page = 1
    }
    if (Object.prototype.hasOwnProperty.call(patch, 'q')) {
      setSearchDraft(patch.q)
      setDebouncedSearch((current) => ({ ...current, q: patch.q }))
    }
    if (Object.prototype.hasOwnProperty.call(patch, 'location')) {
      setLocationDraft(patch.location)
      setDebouncedSearch((current) => ({ ...current, location: patch.location }))
    }
    setSearchParams(searchFromFilters(next), { replace: true })
  }

  const directoryData = players.data ?? lastDirectory
  const hasLoadedOnce = lastDirectory != null || players.data != null

  const rows = useMemo(
    () => rowsFromPlayerPayload(directoryData).map((row) => normalizeDirectoryRow(row)),
    [directoryData],
  )
  const total = directoryTotal(directoryData, rows.length)
  const pageCount = Math.max(1, Math.ceil(total / DIRECTORY_PAGE_SIZE) || 1)
  const page = Math.min(filters.page, pageCount)
  const pool = directoryPool(filters)
  const season = seasonState.data?.season ?? rows[0]?.season_stats?.season
  const nationOptions = [...(nations.data || [])].sort((a, b) =>
    String(a.name || '').localeCompare(String(b.name || '')),
  )
  const defaultSort = pool === 'roster' ? { key: 'ops_plus', direction: 'desc' } : { key: 'name', direction: 'asc' }

  if (
    playerListShowsFullPageLoading({
      loading: players.loading || nations.loading,
      hasData: Boolean(directoryData),
      hasLoadedOnce,
    })
  ) {
    return <LoadingState label="Loading player directory..." />
  }

  if ((players.error || nations.error) && !hasLoadedOnce) {
    return (
      <ErrorState
        error={players.error || nations.error}
        onRetry={() => [players, nations].forEach((query) => query.reload())}
      />
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Player Directory"
        title="Player List"
        subtitle={`Current season ${season ?? '—'} — search, location, nations, roster, and retired.`}
        meta={[
          { label: 'Season', value: season != null ? String(season) : '—', tone: 'accent' },
          { label: 'Listed', value: String(total) },
        ]}
        actions={
          <Link to="/history" className="rounded-xl border border-slate-700 px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-slate-100">
            Past seasons →
          </Link>
        }
      />

      <Panel
        title="Player List"
        subtitle="On club roster is the default. Both roster toggles off shows free agents. All lists every player, including amateurs."
      >
        <div className="mb-4 flex flex-wrap gap-3">
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
            Search
            <input
              aria-label="Search players"
              type="search"
              placeholder="First, last, or full name"
              value={searchDraft}
              onFocus={() => {
                searchFocused.current = true
              }}
              onBlur={() => {
                searchFocused.current = false
              }}
              onChange={(event) => setSearchDraft(event.target.value)}
              className={filterControlClass}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
            Location
            <input
              aria-label="Location search"
              type="search"
              placeholder="Birthplace, club, or nation"
              value={locationDraft}
              onFocus={() => {
                locationFocused.current = true
              }}
              onBlur={() => {
                locationFocused.current = false
              }}
              onChange={(event) => setLocationDraft(event.target.value)}
              className={filterControlClass}
            />
          </label>
          <label className="flex items-end gap-2 pb-1.5 text-sm text-ink">
            <input
              aria-label="All players"
              type="checkbox"
              checked={filters.all}
              onChange={(event) => updateFilters({ all: event.target.checked })}
            />
            All
          </label>
          <label className="flex items-end gap-2 pb-1.5 text-sm text-ink">
            <input
              aria-label="On club roster"
              type="checkbox"
              checked={filters.roster}
              disabled={filters.all}
              onChange={(event) => updateFilters({ roster: event.target.checked })}
            />
            On club roster
          </label>
          <label className="flex items-end gap-2 pb-1.5 text-sm text-ink">
            <input
              aria-label="Retired"
              type="checkbox"
              checked={filters.retired}
              disabled={filters.all}
              onChange={(event) => updateFilters({ retired: event.target.checked })}
            />
            Retired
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
            Second nation
            <select
              aria-label="Second nation"
              value={filters.nationIdB}
              onChange={(event) => updateFilters({ nationIdB: event.target.value })}
              className={filterControlClass}
            >
              <option value="">Any</option>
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
        {filters.all ? (
          <p className="mb-3 text-sm text-ink-muted">
            All shows every player. Roster and Retired toggles are ignored until All is off.
          </p>
        ) : null}
        <DataTable
          key={`${pool}-${defaultSort.key}`}
          rows={rows}
          emptyText="No players found."
          sortable
          defaultSort={defaultSort}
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
              key: 'nationality',
              header: 'Nation',
              render: (row) => row.nationality || '—',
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
              sortAccessor: (row) => row.season_stats?.pa ?? -1,
              render: (row) => statText(row, 'pa'),
            },
            {
              key: 'avg',
              header: 'AVG',
              sortAccessor: (row) => row.season_stats?.avg ?? -1,
              render: (row) => statText(row, 'avg', 3),
            },
            {
              key: 'hr',
              header: 'HR',
              sortAccessor: (row) => row.season_stats?.hr ?? -1,
              render: (row) => statText(row, 'hr'),
            },
            {
              key: 'ops_plus',
              header: 'OPS+',
              sortAccessor: (row) => row.season_stats?.ops_plus ?? -1,
              render: (row) => statText(row, 'ops_plus'),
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
        {total > DIRECTORY_PAGE_SIZE ? (
          <div className="mt-4 flex flex-wrap items-center gap-3 text-sm text-ink">
            <button
              type="button"
              className="rounded-xl border border-rule px-3 py-1.5 disabled:opacity-40"
              disabled={page <= 1}
              onClick={() => updateFilters({ page: page - 1 })}
            >
              Previous
            </button>
            <span>
              Page {page} of {pageCount} · showing {rows.length} of {total}
            </span>
            <button
              type="button"
              className="rounded-xl border border-rule px-3 py-1.5 disabled:opacity-40"
              disabled={page >= pageCount}
              onClick={() => updateFilters({ page: page + 1 })}
            >
              Next
            </button>
          </div>
        ) : null}
      </Panel>
    </div>
  )
}

export default Players
