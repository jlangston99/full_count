/*
 * FILE GUIDE — FreeAgents.jsx
 * What this is: Unsigned pro directory (SIM-224 / SIM-515).
 * What the user sees: Free agents filtered by name, position, nation, and overall;
 *   read-only club offer counts/summaries from fa_offers (no negotiation UI).
 * API endpoints: GET /api/players/free-agents, GET /api/nations
 */
import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import { useJson } from '../lib/api.js'
import { formatContractMoney } from '../lib/format.js'

function offerSummary(offers) {
  const rows = Array.isArray(offers) ? offers : []
  if (!rows.length) return '—'
  const best = [...rows].sort((a, b) => Number(b.total || 0) - Number(a.total || 0))[0]
  return `${best.years}yr · ${formatContractMoney(best.aav)} AAV`
}

function matchesName(row, nameQuery) {
  const needle = String(nameQuery || '').trim().toLowerCase()
  if (!needle) return true
  return String(row?.name || '')
    .toLowerCase()
    .includes(needle)
}

const POSITIONS = ['C', '1B', '2B', '3B', 'SS', 'LF', 'CF', 'RF', 'DH', 'SP', 'RP', 'CL']

/**
 * Free-agent pool. Clubs sign these players during the offseason.
 */
function FreeAgents() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [nameQuery, setNameQuery] = useState(searchParams.get('name') || '')
  const [nationId, setNationId] = useState(searchParams.get('nation_id') || '')
  const [position, setPosition] = useState(searchParams.get('position') || '')
  const [minOverall, setMinOverall] = useState(searchParams.get('min_overall') || '')
  const nations = useJson('/api/nations')

  const query = useMemo(() => {
    const params = new URLSearchParams()
    params.set('limit', '500')
    if (nationId) params.set('nation_id', nationId)
    if (position) params.set('position', position)
    if (minOverall !== '') params.set('min_overall', minOverall)
    return `/api/players/free-agents?${params.toString()}`
  }, [nationId, position, minOverall])

  const pool = useJson(query, { deps: [query] })

  function applyFilters(next) {
    const nextName = next.nameQuery ?? nameQuery
    const nation = next.nationId ?? nationId
    const nextPosition = next.position ?? position
    const nextOverall = next.minOverall ?? minOverall
    setNameQuery(nextName)
    setNationId(nation)
    setPosition(nextPosition)
    setMinOverall(nextOverall)
    const params = new URLSearchParams()
    if (nextName.trim()) params.set('name', nextName.trim())
    if (nation) params.set('nation_id', nation)
    if (nextPosition) params.set('position', nextPosition)
    if (nextOverall !== '') params.set('min_overall', nextOverall)
    setSearchParams(params, { replace: true })
  }

  if ((pool.loading || nations.loading) && !pool.data) {
    return <LoadingState label="Loading free agent pool..." />
  }

  if (pool.error || nations.error) {
    return (
      <ErrorState
        error={pool.error || nations.error}
        onRetry={() => {
          pool.reload()
          nations.reload()
        }}
      />
    )
  }

  const rows = (pool.data?.players || []).filter((row) => matchesName(row, nameQuery))
  const nationOptions = [...(nations.data || [])].sort((a, b) =>
    String(a.name || '').localeCompare(String(b.name || '')),
  )

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Player movement"
        title="Free agents"
        subtitle="Unsigned players clubs can sign. Amateurs older than 21 join this pool in the offseason. Saved club offers show as read-only counts — open a player for terms and payroll band."
        meta={[
          { label: 'Showing', value: String(rows.length), tone: 'accent' },
          { label: 'Season', value: pool.data?.season != null ? String(pool.data.season) : '—' },
        ]}
        actions={
          <Link
            to="/transactions"
            className="rounded-xl border border-slate-700 px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-slate-100"
          >
            Transactions
          </Link>
        }
      />

      <Panel
        title="Free agent pool"
        subtitle="Filter by name, position, nation, or minimum overall. Offers are read-only (SIM-515); negotiation UI is out of scope."
      >
        <div className="mb-4 flex flex-wrap gap-3">
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-slate-400">
            Name
            <input
              type="search"
              value={nameQuery}
              onChange={(event) => applyFilters({ nameQuery: event.target.value })}
              placeholder="e.g. Burlin"
              className="min-w-[14rem] rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-slate-100"
              aria-label="Filter free agents by name"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-slate-400">
            Position
            <select
              value={position}
              onChange={(event) => applyFilters({ position: event.target.value })}
              className="rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-slate-100"
              aria-label="Filter free agents by position"
            >
              <option value="">All positions</option>
              {POSITIONS.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.16em] text-slate-400">
            Nation
            <select
              value={nationId}
              onChange={(event) => applyFilters({ nationId: event.target.value })}
              className="min-w-[14rem] rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-slate-100"
              aria-label="Filter free agents by nation"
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
            Min overall
            <input
              type="number"
              min="0"
              max="80"
              value={minOverall}
              onChange={(event) => applyFilters({ minOverall: event.target.value })}
              placeholder="Any"
              className="w-28 rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-slate-100"
              aria-label="Filter free agents by minimum overall"
            />
          </label>
        </div>
        <DataTable
          rows={rows}
          emptyText="No free agents match these filters."
          sortable
          defaultSort={{ key: 'overall', direction: 'desc' }}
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
              key: 'fa_offer_count',
              header: 'Offers',
              sortAccessor: (row) => (Array.isArray(row.fa_offers) ? row.fa_offers.length : 0),
              render: (row) => {
                const count = Array.isArray(row.fa_offers) ? row.fa_offers.length : 0
                return count ? String(count) : '—'
              },
            },
            {
              key: 'fa_offer_best',
              header: 'Top offer',
              sortAccessor: (row) => {
                const offers = Array.isArray(row.fa_offers) ? row.fa_offers : []
                return offers.reduce((best, offer) => Math.max(best, Number(offer.total || 0)), 0)
              },
              render: (row) => offerSummary(row.fa_offers),
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default FreeAgents
