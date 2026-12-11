/*
 * FILE GUIDE — Standings.jsx
 * What this is: Full standings with league filter and grouping modes.
 * What the user sees: Division/league/wildcard/qualifier grouped tables.
 * API endpoints: GET /api/leagues, /api/standings, /api/leagues/:id/relegation-rules
 */
// --- Section: Imports ---
import { useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader } from '../components/AppSection.jsx'
import SeasonFilter from '../components/SeasonFilter.jsx'
import StandingsGroupToggle from '../components/StandingsGroupToggle.jsx'
import StandingsGroupView from '../components/StandingsGroupView.jsx'
import { useJson } from '../lib/api.js'
import {
  buildCsvFilename,
  buildStandingsCsvTable,
  downloadCsvText,
  rowsToCsv,
  seasonFilenamePart,
} from '../lib/csvExport.js'
import { STANDINGS_STAT_COLUMNS } from '../lib/standingsColumns.jsx'
import { useSeasonSelection } from '../lib/season.js'
import {
  detectStandingsFeatures,
  getAvailableGroupModes,
  normalizeStandingsGroup,
} from '../lib/standings.js'


// --- Section: Constants ---
const STANDINGS_COLUMNS = STANDINGS_STAT_COLUMNS

/**
 * Full standings page with grouping modes.
 */
function Standings() {
  const [searchParams, setSearchParams] = useSearchParams()
  const { season, setSeason, availableYears, seasonState, latest, years } = useSeasonSelection()
  const selectedLeague = searchParams.get('league') || ''
  const relegationRules = useJson(selectedLeague ? `/api/leagues/${selectedLeague}/relegation-rules` : null, {
    enabled: Boolean(selectedLeague),
    deps: [selectedLeague],
  })
  const standingsFeatures = detectStandingsFeatures(relegationRules.data || [])
  const scopedToLeague = Boolean(selectedLeague)
  const groupMode = normalizeStandingsGroup(searchParams.get('group') || (scopedToLeague ? 'division' : 'league'), {
    ...standingsFeatures,
    scopedToLeague,
  })
  const standingsGroupModes = getAvailableGroupModes({ ...standingsFeatures, scopedToLeague })
  const leagues = useJson('/api/leagues')
  const standings = useJson(
    selectedLeague
      ? `/api/standings?league=${selectedLeague}&season=${season}`
      : `/api/standings?season=${season}`,
    {
      enabled: !selectedLeague || !relegationRules.loading,
      deps: [selectedLeague, relegationRules.loading, season],
    },
  )

  function updateSearchParam(key, value) {
    const next = new URLSearchParams(searchParams)
    if (value) {
      next.set(key, value)
    } else {
      next.delete(key)
    }
    setSearchParams(next)
  }

  const standingsReady = Array.isArray(standings.data)
  const selectedLeagueMeta = (leagues.data || []).find((league) => String(league.id) === String(selectedLeague))

  function exportStandingsCsv() {
    if (!standingsReady) {
      return
    }
    const table = buildStandingsCsvTable({
      rows: standings.data || [],
      groupMode,
      scopedToLeague,
      groupOptions: standingsFeatures,
    })
    const filename = buildCsvFilename([
      'standings',
      seasonFilenamePart(season),
      selectedLeagueMeta?.abbreviation || selectedLeagueMeta?.name || (selectedLeague ? `league-${selectedLeague}` : 'all'),
      groupMode,
    ])
    downloadCsvText(rowsToCsv(table.headers, table.rows), filename)
  }

  if ((leagues.loading || standings.loading || relegationRules.loading || years.loading) && !standings.data) {
    return <LoadingState label="Loading standings tables..." />
  }

  if (leagues.error || standings.error || relegationRules.error || years.error) {
    return (
      <ErrorState
        error={leagues.error || standings.error || relegationRules.error || years.error}
        onRetry={() => [leagues, standings, relegationRules, seasonState, latest, years].forEach((query) => query.reload())}
      />
    )
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Global Table"
        title="Standings"
        subtitle="League-by-league performance tables with current games-back context."
        meta={[
          { label: 'Season', value: String(season), tone: 'accent' },
          { label: 'Leagues', value: selectedLeague || 'All', tone: 'accent' },
        ]}
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <SeasonFilter season={season} years={availableYears} onChange={setSeason} />
            <StandingsGroupToggle
              value={groupMode}
              modes={standingsGroupModes}
              onChange={(mode) => updateSearchParam('group', mode)}
            />
            <select
              value={selectedLeague}
              onChange={(event) => updateSearchParam('league', event.target.value)}
              className="rounded-xl border border-slate-700 bg-slate-900/80 px-2 py-1.5 text-sm text-slate-100 outline-none transition focus:border-cyan-400"
            >
              <option value="">All leagues</option>
              {(leagues.data || []).map((league) => (
                <option key={league.id} value={league.id}>
                  {league.name}
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!standingsReady}
              onClick={exportStandingsCsv}
              className="rounded-xl border border-slate-700 px-3 py-1.5 text-sm text-slate-200 transition hover:border-cyan-400 hover:text-cyan-100 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Export CSV
            </button>
          </div>
        }
      />

      <StandingsGroupView
        rows={standings.data || []}
        groupMode={groupMode}
        scopedToLeague={scopedToLeague}
        groupOptions={standingsFeatures}
        columns={STANDINGS_COLUMNS}
        sortable={groupMode !== 'qualifiers'}
        emptyText="No standings rows available."
      />
    </div>
  )
}

export default Standings
