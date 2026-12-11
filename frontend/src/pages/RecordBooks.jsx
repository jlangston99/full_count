/*
 * FILE GUIDE — RecordBooks.jsx
 * What this is: League / tournament-class record book (single-season + career).
 * What the user sees: Current holders, previous holders, and recent break notes.
 * API endpoints: GET /api/records/league/:id, GET /api/records/tournament?class=
 */
import { useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel, StatGrid } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EntityLink from '../components/EntityLink.jsx'
import { useJson } from '../lib/api.js'
import { formatDecimal } from '../lib/format.js'

function formatRecordValue(value, format) {
  if (value === null || value === undefined) {
    return '—'
  }
  if (format === 'avg') {
    return formatDecimal(value, 3)
  }
  if (format === 'era') {
    return formatDecimal(value, 2)
  }
  return String(value)
}

function HolderCell({ row }) {
  if (!row.holder_player_id) {
    return <span className="text-slate-500">—</span>
  }
  return (
    <EntityLink type="player" id={row.holder_player_id}>
      {row.holder_player_name || `Player ${row.holder_player_id}`}
    </EntityLink>
  )
}

function PreviousCell({ row }) {
  const prev = row.previous_holder || {}
  if (!prev.player_id) {
    return <span className="text-slate-500">—</span>
  }
  return (
    <span className="text-sm text-slate-300">
      <EntityLink type="player" id={prev.player_id}>
        {prev.player_name || `Player ${prev.player_id}`}
      </EntityLink>
      <span className="ml-2 font-mono text-xs text-slate-500">
        {formatRecordValue(prev.value, row.format)}
        {prev.season_set ? ` (${prev.season_set})` : ''}
      </span>
    </span>
  )
}

function RecordBooks() {
  const { leagueId } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const scope = searchParams.get('scope') || ''
  const competition = searchParams.get('competition') || 'league'
  const tournamentClass = searchParams.get('class') || ''
  const fromSeason = searchParams.get('from_season') || ''
  const toSeason = searchParams.get('to_season') || ''

  const [draftClass, setDraftClass] = useState(tournamentClass)

  const leaguePath = useMemo(() => {
    if (!leagueId || competition !== 'league') {
      return null
    }
    const params = new URLSearchParams()
    if (scope) {
      params.set('scope', scope)
    }
    if (fromSeason) {
      params.set('from_season', fromSeason)
    }
    if (toSeason) {
      params.set('to_season', toSeason)
    }
    const qs = params.toString()
    return `/api/records/league/${leagueId}${qs ? `?${qs}` : ''}`
  }, [leagueId, competition, scope, fromSeason, toSeason])

  const tournamentPath = useMemo(() => {
    if (competition !== 'tournament' || !tournamentClass) {
      return null
    }
    const params = new URLSearchParams()
    params.set('class', tournamentClass)
    if (scope) {
      params.set('scope', scope)
    }
    if (fromSeason) {
      params.set('from_season', fromSeason)
    }
    if (toSeason) {
      params.set('to_season', toSeason)
    }
    return `/api/records/tournament?${params.toString()}`
  }, [competition, tournamentClass, scope, fromSeason, toSeason])

  const query = useJson(competition === 'tournament' ? tournamentPath : leaguePath)

  const setParam = (key, value) => {
    const next = new URLSearchParams(searchParams)
    if (value === '' || value == null) {
      next.delete(key)
    } else {
      next.set(key, String(value))
    }
    setSearchParams(next)
  }

  if (competition === 'tournament' && !tournamentClass) {
    return (
      <div className="space-y-6">
        <PageHeader
          eyebrow="Record books"
          title="Tournament class"
          subtitle="Enter a recurring tournament name to open its record book."
        />
        <Panel title="Choose tournament class" subtitle="Matches editions that share the same name.">
          <form
            className="flex flex-wrap gap-3"
            onSubmit={(event) => {
              event.preventDefault()
              setParam('class', draftClass.trim())
              setParam('competition', 'tournament')
            }}
          >
            <input
              value={draftClass}
              onChange={(event) => setDraftClass(event.target.value)}
              placeholder="e.g. World Cup"
              className="min-w-[16rem] flex-1 rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none focus:border-cyan-400"
            />
            <button
              type="submit"
              className="rounded-xl border border-cyan-500/40 bg-cyan-500/10 px-3 py-2 text-sm text-cyan-100 hover:border-cyan-400"
            >
              Open book
            </button>
          </form>
        </Panel>
      </div>
    )
  }

  if (competition === 'league' && !leagueId) {
    return (
      <div className="space-y-6">
        <PageHeader
          eyebrow="Record books"
          title="Pick a league"
          subtitle="Open record books from League Detail or History, or switch to a tournament class."
        />
        <Panel title="How to open" subtitle="League books are scoped to one competition.">
          <p className="text-sm text-slate-300">
            Use the Record books link on a league page, or choose Tournament class above via the competition filter
            once you open any book URL.
          </p>
          <div className="mt-4">
            <button
              type="button"
              onClick={() => setParam('competition', 'tournament')}
              className="rounded-xl border border-cyan-500/40 bg-cyan-500/10 px-3 py-2 text-sm text-cyan-100 hover:border-cyan-400"
            >
              Browse tournament class
            </button>
          </div>
        </Panel>
      </div>
    )
  }

  if (query.loading && !query.data) {
    return <LoadingState label="Loading record books..." />
  }

  if (query.error) {
    return <ErrorState error={query.error} onRetry={query.reload} />
  }

  const data = query.data || {}
  const records = data.records || []
  const recentBreaks = data.recent_breaks || []
  const batting = records.filter((row) => row.category === 'batting')
  const pitching = records.filter((row) => row.category === 'pitching')
  const title =
    competition === 'tournament'
      ? data.tournament_class || tournamentClass
      : data.league_name || `League ${leagueId}`

  const recordColumns = [
    { key: 'label', header: 'Record' },
    {
      key: 'scope',
      header: 'Scope',
      render: (row) => (row.scope === 'career' ? 'Career' : 'Season'),
    },
    {
      key: 'value',
      header: 'Mark',
      render: (row) => (
        <span className="font-mono text-cyan-200">{formatRecordValue(row.value, row.format)}</span>
      ),
    },
    { key: 'holder', header: 'Holder', render: (row) => <HolderCell row={row} /> },
    {
      key: 'season_set',
      header: 'Set',
      render: (row) => row.season_set || '—',
    },
    { key: 'previous', header: 'Previous', render: (row) => <PreviousCell row={row} /> },
    {
      key: 'break',
      header: 'Break note',
      render: (row) =>
        row.recent_break?.headline ? (
          <span className="text-amber-200/90">{row.recent_break.headline}</span>
        ) : (
          <span className="text-slate-500">—</span>
        ),
    },
  ]

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Record books"
        title={title}
        subtitle="Single-season and career marks — previous holders shown when a record falls."
        meta={[
          { label: 'Competition', value: competition === 'tournament' ? 'Tournament' : 'League', tone: 'accent' },
          { label: 'Records', value: String(records.length) },
          { label: 'Recent breaks', value: String(recentBreaks.length) },
        ]}
        actions={
          <div className="flex flex-wrap items-center gap-3">
            {leagueId ? (
              <Link
                to={`/leagues/${leagueId}`}
                className="rounded-xl border border-slate-700 px-3 py-2 text-sm text-slate-200 hover:border-cyan-400"
              >
                League detail
              </Link>
            ) : null}
            <select
              value={competition}
              onChange={(event) => {
                const next = event.target.value
                setParam('competition', next === 'league' ? '' : next)
                if (next === 'league') {
                  setParam('class', '')
                }
              }}
              className="rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none focus:border-cyan-400"
            >
              <option value="league">League</option>
              <option value="tournament">Tournament class</option>
            </select>
            <select
              value={scope}
              onChange={(event) => setParam('scope', event.target.value)}
              className="rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none focus:border-cyan-400"
            >
              <option value="">Season + career</option>
              <option value="season">Single-season</option>
              <option value="career">Career</option>
            </select>
            <input
              type="number"
              placeholder="From season"
              value={fromSeason}
              onChange={(event) => setParam('from_season', event.target.value)}
              className="w-28 rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none focus:border-cyan-400"
            />
            <input
              type="number"
              placeholder="To season"
              value={toSeason}
              onChange={(event) => setParam('to_season', event.target.value)}
              className="w-28 rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none focus:border-cyan-400"
            />
          </div>
        }
      />

      <StatGrid
        items={[
          { label: 'Batting marks', value: batting.length, help: 'Counting + rate records' },
          { label: 'Pitching marks', value: pitching.length, help: 'Counting + rate records' },
          { label: 'Break notes', value: recentBreaks.length, help: 'Recent record changes' },
        ]}
      />

      {recentBreaks.length ? (
        <Panel title="Recent record breaks" subtitle="Visible notes when a mark falls.">
          <ul className="space-y-2 text-sm">
            {recentBreaks.slice(0, 12).map((event) => (
              <li
                key={event.id}
                className="flex flex-wrap items-baseline justify-between gap-3 border-b border-slate-800/80 py-2 last:border-0"
              >
                <span className="text-amber-100">{event.headline}</span>
                <span className="font-mono text-xs text-slate-500">
                  {event.season} · {event.scope} · {event.label}
                </span>
              </li>
            ))}
          </ul>
        </Panel>
      ) : null}

      <Panel title="Batting" subtitle="Current holders for this book.">
        <DataTable rows={batting} emptyText="No batting records yet." columns={recordColumns} />
      </Panel>

      <Panel title="Pitching" subtitle="Current holders for this book.">
        <DataTable rows={pitching} emptyText="No pitching records yet." columns={recordColumns} />
      </Panel>
    </div>
  )
}

export default RecordBooks
