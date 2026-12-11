/*
 * FILE GUIDE — Transactions.jsx
 * What this is: Commissioner transaction ledger (signings, retirements, releases, trades).
 * What the user sees: Filterable chronological roster moves with deep links, plus retirement class report.
 * Trade rows list both clubs and the players each club sent.
 * API endpoints: GET /api/transactions, GET /api/transactions/seasons, GET /api/offseason/:season/retirements
 */
// --- Section: Imports ---
import { useMemo } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { entityPath } from '../lib/entityPath.js'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import { TransactionPlayerLink, TransactionTeamLink } from '../components/TransactionEntityLinks.jsx'
import PillBadge from '../components/PillBadge.jsx'
import { useJson } from '../lib/api.js'
import { formatSimWhen, statusLabel } from '../lib/format.js'
import { formatWhySignedLine } from '../lib/signingWhy.js'

const EVENT_TYPES = [
  { value: '', label: 'All types' },
  { value: 'sign', label: 'Signing' },
  { value: 'release', label: 'Release' },
  { value: 'debut', label: 'Debut' },
  { value: 'retire', label: 'Retirement' },
  { value: 'trade', label: 'Trade' },
  { value: 'call_up', label: 'Call-up' },
  { value: 'nt_return', label: 'National team return' },
  { value: 'position_change', label: 'Position change' },
]

/**
 * Build query string for transaction filters.
 */
function buildQuery(params) {
  const search = new URLSearchParams()
  search.set('limit', '100')
  if (params.season) search.set('season', String(params.season))
  if (params.teamId) search.set('team_id', params.teamId)
  if (params.playerId) search.set('player_id', params.playerId)
  if (params.nationId) search.set('nation_id', params.nationId)
  if (params.type) search.set('type', params.type)
  return search.toString()
}

/**
 * Link a club name from a trade payload.
 */
function TradeClubLink({ teamId, name }) {
  const path = entityPath('team', teamId)
  const label = name || (teamId ? `Team ${teamId}` : 'Club')
  if (!path) {
    return label
  }
  return (
    <Link to={path} className="font-semibold text-sky-300 hover:text-sky-200">
      {label}
    </Link>
  )
}

/**
 * Comma-separated player links for one side of a trade.
 */
function TradePlayerList({ players }) {
  const entries = players || []
  if (entries.length === 0) {
    return '—'
  }
  return entries.map((entry, index) => {
    const playerId = entry?.player_id ?? entry?.id
    const name = entry?.name || (playerId ? `Player ${playerId}` : 'Player')
    const position = entry?.position ? ` (${entry.position})` : ''
    const path = entityPath('player', playerId)
    const node = path ? (
      <Link to={path} className="text-sky-300 hover:text-sky-200">
        {name}
        {position}
      </Link>
    ) : (
      <span>
        {name}
        {position}
      </span>
    )
    return (
      <span key={playerId || `${name}-${index}`}>
        {index > 0 ? ', ' : null}
        {node}
      </span>
    )
  })
}

/**
 * Both clubs on a trade row.
 */
function TradeClubs({ row }) {
  const payload = row.payload || {}
  const fromId = (payload.from_team_ids || [])[0]
  const toId = (payload.to_team_ids || [])[0]
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <TradeClubLink teamId={fromId} name={payload.from_team_name} />
      <span className="text-slate-500">↔</span>
      <TradeClubLink teamId={toId} name={payload.to_team_name} />
    </span>
  )
}

/**
 * Players each club sent, shown under the trade headline.
 */
function TradeParties({ row }) {
  const payload = row.payload || {}
  const fromId = (payload.from_team_ids || [])[0]
  const toId = (payload.to_team_ids || [])[0]
  return (
    <div className="mt-2 space-y-1 text-xs text-slate-300">
      <p>
        <TradeClubLink teamId={fromId} name={payload.from_team_name} /> sends{' '}
        <TradePlayerList players={payload.players_out} />
      </p>
      <p>
        <TradeClubLink teamId={toId} name={payload.to_team_name} /> sends{' '}
        <TradePlayerList players={payload.players_in} />
      </p>
    </div>
  )
}

/**
 * Transaction ledger page for commissioner review.
 */
function Transactions() {
  const [searchParams, setSearchParams] = useSearchParams()
  const seasons = useJson('/api/transactions/seasons')
  const seasonState = useJson('/api/season/state')
  const nations = useJson('/api/nations?limit=500')

  const availableYears = useMemo(() => {
    const list = [...(seasons.data || [])]
    const current = seasonState.data?.season
    if (current && !list.includes(current)) {
      list.unshift(current)
    }
    return [...new Set(list)].sort((a, b) => b - a)
  }, [seasons.data, seasonState.data])

  const selectedSeason =
    searchParams.get('season') ||
    (availableYears[0] != null ? String(availableYears[0]) : '') ||
    (seasonState.data?.season != null ? String(seasonState.data.season) : '')
  const selectedType = searchParams.get('type') || ''
  const showRetirementClass = selectedType === 'retire' || selectedType === ''

  const query = buildQuery({
    season: searchParams.get('season') || '',
    teamId: searchParams.get('team_id') || '',
    playerId: searchParams.get('player_id') || '',
    nationId: searchParams.get('nation_id') || '',
    type: selectedType,
  })

  const transactions = useJson(`/api/transactions?${query}`, {
    deps: [query],
  })
  const retirementClass = useJson(
    selectedSeason && showRetirementClass ? `/api/offseason/${selectedSeason}/retirements` : null,
    { deps: [selectedSeason, showRetirementClass] },
  )

  function updateParam(key, value) {
    const next = new URLSearchParams(searchParams)
    if (value) {
      next.set(key, value)
    } else {
      next.delete(key)
    }
    setSearchParams(next)
  }

  if ((transactions.loading || seasons.loading) && !transactions.data) {
    return <LoadingState label="Loading transaction ledger..." />
  }

  if (transactions.error || seasons.error) {
    return (
      <ErrorState
        error={transactions.error || seasons.error}
        onRetry={() => [transactions, seasons].forEach((q) => q.reload())}
      />
    )
  }

  const items = transactions.data || []
  const retirements = retirementClass.data?.retirements || []

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Commissioner Inbox"
        title="Transactions"
        subtitle="Chronological ledger of signings, retirements, and roster moves."
        meta={[{ label: 'Entries', value: String(items.length), tone: 'accent' }]}
      />

      <Panel title="Filters" subtitle="Narrow by club, player, nation, type, or date range.">
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <label className="block space-y-1 text-xs uppercase tracking-[0.16em] text-slate-400">
            Season
            <select
              value={searchParams.get('season') || ''}
              onChange={(event) => updateParam('season', event.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100"
            >
              <option value="">All seasons</option>
              {availableYears.map((year) => (
                <option key={year} value={year}>
                  {year}
                </option>
              ))}
            </select>
          </label>
          <label className="block space-y-1 text-xs uppercase tracking-[0.16em] text-slate-400">
            Type
            <select
              value={selectedType}
              onChange={(event) => updateParam('type', event.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100"
            >
              {EVENT_TYPES.map((option) => (
                <option key={option.value || 'all'} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label className="block space-y-1 text-xs uppercase tracking-[0.16em] text-slate-400">
            Team ID
            <input
              value={searchParams.get('team_id') || ''}
              onChange={(event) => updateParam('team_id', event.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100"
              placeholder="Optional"
            />
          </label>
          <label className="block space-y-1 text-xs uppercase tracking-[0.16em] text-slate-400">
            Player ID
            <input
              value={searchParams.get('player_id') || ''}
              onChange={(event) => updateParam('player_id', event.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100"
              placeholder="Optional"
            />
          </label>
          <label className="block space-y-1 text-xs uppercase tracking-[0.16em] text-slate-400">
            Nation
            <select
              value={searchParams.get('nation_id') || ''}
              onChange={(event) => updateParam('nation_id', event.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100"
            >
              <option value="">All nations</option>
              {(nations.data || []).map((nation) => (
                <option key={nation.id} value={nation.id}>
                  {nation.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <p className="mt-3 text-xs text-slate-500">
          Tip: filter type to{' '}
          <button type="button" className="text-sky-400 underline" onClick={() => updateParam('type', 'retire')}>
            Retirement
          </button>{' '}
          to focus the ledger on the class below. Browse the{' '}
          <Link to="/players/free-agents" className="text-sky-400 underline">
            free agent pool
          </Link>{' '}
          for unsigned pros.
        </p>
      </Panel>

      {showRetirementClass && selectedSeason ? (
        <Panel
          title={`Retirement class · ${selectedSeason}`}
          subtitle="Players who left the game this season. Career pages remain available."
        >
          {retirementClass.loading && !retirementClass.data ? (
            <p className="text-sm text-slate-400">Loading retirement class…</p>
          ) : retirementClass.error ? (
            <p className="text-sm text-rose-300">
              {retirementClass.error.message || 'Could not load retirements.'}
            </p>
          ) : retirements.length === 0 ? (
            <p className="text-sm text-slate-400">No retirements recorded for this season yet.</p>
          ) : (
            <DataTable
              rows={retirements}
              emptyText="No retirements recorded for this season yet."
              getRowKey={(row) => row.player_id}
              columns={[
                {
                  key: 'name',
                  header: 'Player',
                  render: (row) => (
                    <Link to={`/players/${row.player_id}`} className="font-semibold text-sky-300 hover:text-sky-200">
                      {row.name}
                    </Link>
                  ),
                },
                { key: 'position', header: 'Pos' },
                { key: 'age', header: 'Age' },
                {
                  key: 'team_name',
                  header: 'Last club',
                  render: (row) =>
                    row.team_id ? (
                      <Link to={`/teams/${row.team_id}`} className="text-sky-300 hover:text-sky-200">
                        {row.team_name || 'Club'}
                      </Link>
                    ) : (
                      row.team_name || '—'
                    ),
                },
                {
                  key: 'overall',
                  header: 'Overall',
                  render: (row) => (row.overall != null ? String(row.overall) : '—'),
                },
              ]}
            />
          )}
        </Panel>
      ) : null}

      <Panel title="Ledger" subtitle="Newest entries first. Deep links open player and club profiles.">
        <DataTable
          rows={items}
          emptyText="No transactions yet. Confirm an offseason to log retirements and signings."
          getRowKey={(row) => row.id}
          columns={[
            {
              key: 'headline',
              header: 'Headline',
              render: (row) => {
                const whyLine = row.type === 'sign' ? formatWhySignedLine(row) : null
                return (
                  <div>
                    <p className="font-semibold text-ink">{row.headline}</p>
                    {row.detail ? <p className="mt-1 text-xs text-ink-muted">{row.detail}</p> : null}
                    {whyLine ? (
                      <p className="mt-1 text-xs font-medium text-ink-muted">{whyLine}</p>
                    ) : null}
                    {row.type === 'trade' ? <TradeParties row={row} /> : null}
                  </div>
                )
              },
            },
            {
              key: 'type',
              header: 'Type',
              render: (row) => <PillBadge value={statusLabel(row.type)} tone="accent" />,
            },
            { key: 'season', header: 'Season' },
            {
              key: 'player',
              header: 'Player',
              render: (row) =>
                row.type === 'trade' ? (
                  <div className="space-y-1">
                    <TradePlayerList players={row.payload?.players_out} />
                    <TradePlayerList players={row.payload?.players_in} />
                  </div>
                ) : (
                  <TransactionPlayerLink row={row} />
                ),
            },
            {
              key: 'team',
              header: 'Club',
              render: (row) => (row.type === 'trade' ? <TradeClubs row={row} /> : <TransactionTeamLink row={row} />),
            },
            {
              key: 'nation',
              header: 'Nation',
              render: (row) => row.nation?.name || '—',
            },
            {
              key: 'when',
              header: 'When',
              render: (row) => formatSimWhen(row),
            },
          ]}
        />
      </Panel>
    </div>
  )
}

export default Transactions
