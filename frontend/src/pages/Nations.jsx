/*
 * FILE GUIDE — Nations.jsx
 * What this is: International teams Elo rankings with an optional region filter.
 * What the user sees: One rankings table; dropdown filters to a world/custom region.
 * API endpoints: GET /api/nations, /api/teams?include_national=1, /api/nations/elo-extremes,
 *   /api/regions/custom, /api/regions
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import DataTable from '../components/DataTable.jsx'
import LogoBadge from '../components/LogoBadge.jsx'
import { LIST_ABBR_COLUMN } from '../lib/listColumns.jsx'
import { useJson } from '../lib/api.js'
import { formatRecord, getBrandRowStyle } from '../lib/format.js'
import {
  buildNationRankingRegionOptions,
  enrichNationsWithTeams,
  filterNationsByRankingRegion,
  formatLeagueRegionLabel,
  sortNationsByEloRank,
  sortNationsByRegionRank,
  withRegionCompetitionRanks,
} from '../lib/nations.js'

/**
 * Build Nation Columns.
 */
function buildNationColumns({ includeRegionRanks = false } = {}) {
  const columns = []

  // Region ranks lead when filtered so the within-region # is unmistakable.
  if (includeRegionRanks) {
    columns.push(
      {
        key: 'region_rank',
        header: 'Region Rank',
        sortAccessor: (row) => row.region_rank ?? Number.MAX_SAFE_INTEGER,
        render: (row) =>
          row.region_rank != null ? (
            <span className="font-semibold tabular-nums text-cyan-200">#{row.region_rank}</span>
          ) : (
            '—'
          ),
      },
      {
        key: 'region_legacy_rank',
        header: 'Region Legacy',
        sortAccessor: (row) => row.region_legacy_rank ?? Number.MAX_SAFE_INTEGER,
        render: (row) =>
          row.region_legacy_rank != null ? (
            <span className="tabular-nums text-slate-200">#{row.region_legacy_rank}</span>
          ) : (
            '—'
          ),
      },
    )
  }

  columns.push(
    {
      key: 'elo_rank',
      header: includeRegionRanks ? 'Elo Rank (global)' : 'Elo Rank',
      sortAccessor: (row) => row.elo_rank ?? Number.MAX_SAFE_INTEGER,
      render: (row) => (row.elo_rank ? `#${row.elo_rank}` : '—'),
    },
    {
      key: 'legacy_rank',
      header: includeRegionRanks ? 'Legacy (global)' : 'Legacy Rank',
      sortAccessor: (row) => row.legacy_rank ?? Number.MAX_SAFE_INTEGER,
      render: (row) => (row.legacy_rank ? `#${row.legacy_rank}` : '—'),
    },
    {
      key: 'name',
      header: 'Nation',
      sortAccessor: (row) => row.name || '',
      render: (row) => (
        <div className="flex min-w-0 items-center gap-2.5">
          <LogoBadge entity={row} size="xs" shape="rounded-lg" />
          {includeRegionRanks && row.region_rank != null ? (
            <span
              className="shrink-0 rounded-md bg-cyan-400/15 px-1.5 py-0.5 text-[11px] font-semibold tabular-nums text-cyan-100"
              title="Rank within selected region"
            >
              R#{row.region_rank}
            </span>
          ) : null}
          {row.id ? (
            <Link to={`/nations/${row.id}`} className="font-semibold" style={{ color: 'inherit' }}>
              {row.name}
            </Link>
          ) : (
            <span className="font-semibold text-slate-100">{row.name}</span>
          )}
          {row.team_id ? (
            <Link
              to={`/teams/${row.team_id}`}
              className="shrink-0 text-xs text-slate-400 hover:text-slate-200"
              title="National team roster"
            >
              Roster
            </Link>
          ) : null}
          {row.id ? (
            <Link
              to={`/nations/${row.id}/edit`}
              className="shrink-0 text-xs text-slate-400 hover:text-slate-200"
              title="Edit nation quality"
            >
              Edit
            </Link>
          ) : null}
        </div>
      ),
    },
    LIST_ABBR_COLUMN,
    {
      key: 'elo_rating',
      header: 'Elo',
      sortAccessor: (row) => row.elo_rating ?? 0,
      render: (row) => (row.elo_rating != null ? Math.round(row.elo_rating) : '—'),
    },
    {
      key: 'legacy_points',
      header: 'Legacy',
      sortAccessor: (row) => row.legacy_points ?? 0,
      render: (row) => row.legacy_points ?? 0,
    },
    { key: 'elo_games', header: 'Games', sortAccessor: (row) => row.elo_games ?? 0 },
    {
      key: 'baseball_quality',
      header: 'Player cap',
      sortAccessor: (row) => row.baseball_quality ?? 0,
      render: (row) => {
        const stored = row.baseball_quality ?? 0
        const storedTier = row.quality_tier || 'Non-Existent'
        const storedMaxPot = row.max_pot ?? 20 + 10 * stored
        return (
          <div className="min-w-[9rem] leading-snug font-medium text-slate-100">
            {stored} · {storedTier} (pot {storedMaxPot})
          </div>
        )
      },
    },
    {
      key: 'record',
      header: 'Intl Record',
      sortAccessor: (row) => (row.wins ?? 0) - (row.losses ?? 0),
      render: (row) => (row.team_id ? formatRecord(row.wins ?? 0, row.losses ?? 0) : '—'),
    },
  )

  return columns
}

/**
 * National teams rankings page with optional region filter.
 */
function Nations() {
  const nations = useJson('/api/nations')
  const nationalTeams = useJson('/api/teams/picker?include_national=1')
  const eloExtremes = useJson('/api/nations/elo-extremes')
  const customRegions = useJson('/api/regions/custom')
  const regionsCatalog = useJson('/api/regions')
  const [regionFilter, setRegionFilter] = useState('')
  const regionFilterActive = Boolean(regionFilter)
  const nationTableColumns = useMemo(
    () => buildNationColumns({ includeRegionRanks: regionFilterActive }),
    [regionFilterActive],
  )
  const tableDefaultSort = regionFilterActive
    ? { key: 'region_rank', direction: 'asc' }
    : { key: 'elo_rank', direction: 'asc' }

  const regionOptions = useMemo(
    () => buildNationRankingRegionOptions(customRegions.data, regionsCatalog.data),
    [customRegions.data, regionsCatalog.data],
  )

  const rows = useMemo(() => {
    const enriched = enrichNationsWithTeams(nations.data, nationalTeams.data)
    return sortNationsByEloRank(enriched)
  }, [nations.data, nationalTeams.data])

  const filteredRows = useMemo(() => {
    const filtered = filterNationsByRankingRegion(rows, regionFilter, regionOptions)
    if (!regionFilter) {
      return sortNationsByEloRank(filtered)
    }
    return sortNationsByRegionRank(withRegionCompetitionRanks(filtered))
  }, [rows, regionFilter, regionOptions])

  const rankedCount = rows.filter((row) => (row.elo_games || 0) > 0).length
  const topNation = rows[0]
  const extremes = eloExtremes.data
  const nationTeamPath = (nationId) => {
    return nationId != null ? `/nations/${nationId}` : null
  }
  const regionLabel = regionFilter ? formatLeagueRegionLabel(regionFilter) : 'All regions'

  if ((nations.loading || nationalTeams.loading) && !nations.data) {
    return <LoadingState label="Loading national rankings..." />
  }

  if (nations.error || nationalTeams.error) {
    return (
      <ErrorState
        error={nations.error || nationalTeams.error}
        onRetry={() => {
          nations.reload()
          nationalTeams.reload()
        }}
      />
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="International Baseball"
        title="National Rankings"
        subtitle="Global Elo rankings. Filter by region, or open a nation page for rating and rank history charts."
        meta={[
          { label: 'Nations', value: String(filteredRows.length), tone: 'accent' },
          { label: 'Region', value: regionLabel },
          { label: 'Ranked Games', value: String(rankedCount) },
          {
            label: 'No. 1',
            value: topNation?.elo_rank ? `${topNation.name} · ${Math.round(topNation.elo_rating)}` : '—',
            ...(topNation?.id
              ? { to: `/nations/${topNation.id}`, title: `Open ${topNation.name}` }
              : {}),
          },
          ...(extremes?.top
            ? [{
                label: 'Best Ever',
                value: `#${extremes.top.elo_rank} ${extremes.top.name}`,
                ...(nationTeamPath(extremes.top.nation_id)
                  ? {
                      to: nationTeamPath(extremes.top.nation_id),
                      title: `Open ${extremes.top.name}`,
                    }
                  : {}),
              }]
            : []),
          ...(extremes?.bottom
            ? [{
                label: 'Lowest Ranked',
                value: `#${extremes.bottom.elo_rank} ${extremes.bottom.name}`,
                ...(nationTeamPath(extremes.bottom.nation_id)
                  ? {
                      to: nationTeamPath(extremes.bottom.nation_id),
                      title: `Open ${extremes.bottom.name}`,
                    }
                  : {}),
              }]
            : []),
        ]}
        actions={
          <div className="flex flex-wrap items-end gap-3">
            <Link
              to="/players/amateurs"
              className="rounded-xl border border-slate-700 px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-slate-100"
            >
              Amateur pool
            </Link>
            <label className="flex flex-col gap-1 text-xs font-semibold uppercase tracking-[0.18em] text-slate-400">
            Region
            <select
              value={regionFilter}
              onChange={(event) => setRegionFilter(event.target.value)}
              className="min-w-[14rem] rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm font-normal normal-case tracking-normal text-slate-100 outline-none transition focus:border-cyan-400"
              aria-label="Filter national rankings by region"
            >
              <option value="">All regions</option>
              {regionOptions.map((region) => (
                <option key={region.name} value={region.name}>
                  {region.name}
                </option>
              ))}
            </select>
          </label>
          </div>
        }
      />

      <Panel
        title={regionFilter ? `Rankings · ${regionLabel}` : 'Rankings'}
        subtitle={
          regionFilter
            ? `${filteredRows.length} nations · Region Rank + Region Legacy are within ${regionLabel}; Elo/Legacy columns stay global`
            : 'All nations sorted by Elo rank. Pick a Region (top right) to show Region Rank.'
        }
      >
        <DataTable
          key={regionFilter || 'all-regions'}
          rows={filteredRows}
          emptyText={regionFilter ? `No nations in ${regionLabel}.` : 'No nations found.'}
          sortable
          filterable
          filterPlaceholder="Filter nations..."
          filterKeys={['name', 'abbreviation', 'league_region', 'region']}
          defaultSort={tableDefaultSort}
          getRowKey={(row) => row.id}
          getRowStyle={(row) => getBrandRowStyle(row)}
          maxVisibleRows={24}
          columns={nationTableColumns}
        />
      </Panel>
    </div>
  )
}

export default Nations
