/*
 * FILE GUIDE — Amateurs.jsx
 * What this is: Unsigned youth directory (SIM-229). There is no draft.
 * What the user sees: Filterable list of amateurs by nation, age, and position.
 * API endpoints: GET /api/players/amateurs, GET /api/nations
 */
import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import { useJson } from '../lib/api.js'

const POSITIONS = ['C', '1B', '2B', '3B', 'SS', 'LF', 'CF', 'RF', 'DH', 'SP', 'RP', 'CL']
const AGES = [15, 16, 17, 18, 19, 20, 21]

/**
 * Amateur directory. Youngest international youth event is U18. There is no draft.
 */
function Amateurs() {
  const [searchParams, setSearchParams] = useSearchParams()
  const initialNation = searchParams.get('nation_id') || ''
  const [nationId, setNationId] = useState(initialNation)
  const [age, setAge] = useState(searchParams.get('age') || '')
  const [position, setPosition] = useState(searchParams.get('position') || '')
  const nations = useJson('/api/nations')

  const query = useMemo(() => {
    const params = new URLSearchParams()
    params.set('limit', '500')
    if (nationId) params.set('nation_id', nationId)
    if (age) params.set('age', age)
    if (position) params.set('position', position)
    return `/api/players/amateurs?${params.toString()}`
  }, [nationId, age, position])

  const amateurs = useJson(query, { deps: [query] })

  function applyFilters(next) {
    const nation = next.nationId ?? nationId
    const nextAge = next.age ?? age
    const nextPosition = next.position ?? position
    setNationId(nation)
    setAge(nextAge)
    setPosition(nextPosition)
    const params = new URLSearchParams()
    if (nation) params.set('nation_id', nation)
    if (nextAge) params.set('age', nextAge)
    if (nextPosition) params.set('position', nextPosition)
    setSearchParams(params, { replace: true })
  }

  if ((amateurs.loading || nations.loading) && !amateurs.data) {
    return <LoadingState label="Loading amateur pool..." />
  }

  if (amateurs.error || nations.error) {
    return (
      <ErrorState
        error={amateurs.error || nations.error}
        onRetry={() => {
          amateurs.reload()
          nations.reload()
        }}
      />
    )
  }

  const rows = amateurs.data?.players || []
  const nationOptions = [...(nations.data || [])].sort((a, b) =>
    String(a.name || '').localeCompare(String(b.name || '')),
  )

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Youth pool"
        title="Amateurs"
        subtitle="Unsigned players from age 15 through 21. After that they enter free agency. There is no draft. The youngest international youth event is U18 — there is no U15."
        meta={[
          { label: 'Showing', value: String(rows.length), tone: 'accent' },
          { label: 'Season', value: amateurs.data?.season != null ? String(amateurs.data.season) : '—' },
        ]}
        actions={
          <Link
            to="/players"
            className="rounded-xl border border-slate-700 px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-slate-100"
          >
            Pro players
          </Link>
        }
      />

      <Panel
        title="Amateur pool"
        subtitle="Filter by nation, age, or position. Open a player for skills and nation. Pro stats stay empty until they are signed."
      >
        <div className="mb-4 flex flex-wrap gap-3">
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-slate-400">
            Nation
            <select
              value={nationId}
              onChange={(event) => applyFilters({ nationId: event.target.value })}
              className="min-w-[14rem] rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-slate-100"
              aria-label="Filter amateurs by nation"
            >
              <option value="">All nations</option>
              {nationOptions.map((nation) => (
                <option key={nation.id} value={String(nation.id)}>
                  {nation.name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-slate-400">
            Age
            <select
              value={age}
              onChange={(event) => applyFilters({ age: event.target.value })}
              className="rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-slate-100"
              aria-label="Filter amateurs by age"
            >
              <option value="">All ages</option>
              {AGES.map((value) => (
                <option key={value} value={String(value)}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-slate-400">
            Position
            <select
              value={position}
              onChange={(event) => applyFilters({ position: event.target.value })}
              className="rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-slate-100"
              aria-label="Filter amateurs by position"
            >
              <option value="">All positions</option>
              {POSITIONS.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
        </div>
        <DataTable
          rows={rows}
          emptyText="No amateurs match these filters."
          filterable
          filterPlaceholder="Filter amateurs..."
          sortable
          defaultSort={{ key: 'age', direction: 'asc' }}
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
            { key: 'position', header: 'Pos' },
            { key: 'age', header: 'Age' },
            {
              key: 'nation_name',
              header: 'Nation',
              render: (row) =>
                row.nation_id ? (
                  <Link to={`/nations/${row.nation_id}`} className="text-cyan-200 hover:text-cyan-100">
                    {row.nation_name}
                  </Link>
                ) : (
                  '—'
                ),
            },
            {
              key: 'overall',
              header: 'OVR',
              render: (row) => (row.overall != null ? row.overall : '—'),
            },
            {
              key: 'potential',
              header: 'POT',
              render: (row) => (row.potential != null ? row.potential : '—'),
            },
            {
              key: 'youth_events',
              header: 'Youth events',
              sortAccessor: (row) => (row.youth_events || []).join(','),
              render: (row) => (row.youth_events || []).join(' · ') || '—',
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default Amateurs
