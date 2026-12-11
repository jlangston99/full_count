/*
 * FILE GUIDE — Almanac.jsx
 * What this is: Archived season/tournament summary (champion, stage results, standings, leaders, awards).
 * What the user sees: Read-only almanac page for a completed league season or tournament/GAC edition,
 *   including per-stage group tables and bracket outcomes (SIM-341).
 * API endpoints: GET /api/almanac/league/:id/season/:year, /api/almanac/tournament/:id
 */
import { Link, useParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel, PanelColumns, StatGrid } from '../components/AppSection.jsx'
import BracketView from '../components/BracketView.jsx'
import CityText from '../components/CityText.jsx'
import { lossesByTeamIdFromEntries } from '../lib/bracketLayout.js'
import CollapsibleSection from '../components/CollapsibleSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EntrantGrid from '../components/EntrantGrid.jsx'
import EntityLink from '../components/EntityLink.jsx'
import PillBadge from '../components/PillBadge.jsx'
import PoolStandings from '../components/PoolStandings.jsx'
import RaceStandings from '../components/RaceStandings.jsx'
import SeriesView from '../components/SeriesView.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { useJson } from '../lib/api.js'
import { formatDecimal, formatRecord, statusLabel } from '../lib/format.js'
import { readRaceThresholds } from '../lib/raceBoard.js'
import { STANDINGS_WIN_PCT_COLUMN } from '../lib/standingsColumns.jsx'
import { formatEntrantCount } from '../lib/tournamentAuthoring.js'
import {
  LIST_ABBR_COLUMN,
  LIST_CITY_COLUMN,
  LIST_COUNTRY_COLUMN,
  LIST_REGION_COLUMN,
  LIST_TEAM_COLUMN,
} from '../lib/listColumns.jsx'

const POOL_FORMATS = new Set(['pool_play', 'swiss', 'swiss_pool_race', 'round_robin'])

function entrySeedDisplayValue(entry, preferEntrySeed) {
  if (preferEntrySeed) {
    return entry.seed ?? entry.seed_label ?? entry.elo_rank
  }
  return entry.elo_rank ?? entry.seed_label ?? entry.seed
}

function seedByTeamIdFromEntries(entries, preferEntrySeed) {
  return Object.fromEntries(
    (entries || [])
      .filter((entry) => {
        if (entry.team?.id == null) return false
        return entrySeedDisplayValue(entry, preferEntrySeed) != null
      })
      .map((entry) => [entry.team.id, entrySeedDisplayValue(entry, preferEntrySeed)]),
  )
}

/**
 * Map independent multi-bracket shells onto stage-level entries (same as live Tournament page).
 */
function resolveDisplayGroups(stage, groups = [], stageEntries = []) {
  if (!groups.length) {
    return []
  }
  const anyPopulated = groups.some(
    (group) => (group.entries?.length || 0) > 0 || (group.games?.length || 0) > 0 || (group.game_count || 0) > 0,
  )
  if (anyPopulated) {
    return groups
  }

  const config = stage?.config || {}
  const independentCount = Number(config.independent_bracket_count || 0)
  const teamsPerBracket = Number(config.teams_per_bracket || 0)
  const bySourceGroup = (config.seeding?.initial || '') === 'by_source_group'
  const multiBracket = independentCount > 1 || bySourceGroup

  if (!multiBracket) {
    return groups
  }
  if (!stageEntries.length) {
    return []
  }

  const bracketSize =
    teamsPerBracket > 0
      ? teamsPerBracket
      : independentCount > 1
        ? Math.max(1, Math.floor(stageEntries.length / independentCount))
        : Math.max(1, Math.floor(stageEntries.length / groups.length))

  if (bracketSize < 1) {
    return []
  }

  return groups.map((group, index) => {
    const seedStart = index * bracketSize + 1
    const seedEnd = seedStart + bracketSize - 1
    const mapped = stageEntries
      .filter((entry) => {
        const seed = entry.seed
        return seed != null && seed >= seedStart && seed <= seedEnd
      })
      .slice()
      .sort((left, right) => (left.seed || 999) - (right.seed || 999))
    return {
      ...group,
      entries: mapped,
      subtitleHint:
        independentCount > 1 ? `Bracket ${index + 1} · seeds ${seedStart}–${seedEnd}` : undefined,
    }
  })
}

function independentBracketLabels(stage, groups = []) {
  const config = stage?.config || {}
  const independentCount = Number(config.independent_bracket_count || 0)
  if (independentCount <= 1) {
    return null
  }
  if (groups.length >= independentCount) {
    return groups.slice(0, independentCount).map((group, index) => group.name || `Bracket ${index + 1}`)
  }
  return null
}

function qualifyingStageTitle(stage, tournament) {
  if (Number(stage.stage_number) !== 0) {
    return `Stage ${stage.stage_number}: ${stage.name}`
  }
  const abbr =
    tournament?.type === 'gac' ? 'GAC' : tournament?.abbreviation || String(stage.name || '').split(' ')[0] || 'Tournament'
  if (String(stage.name || '').includes('Qualifying Tiebreaker')) {
    return `Stage 0: ${abbr} Qualifying Tiebreaker`
  }
  return `Stage ${stage.stage_number}: ${stage.name}`
}

/**
 * Archived stage body — same widgets as live Tournament, fed by frozen almanac stage payloads.
 */
function AlmanacStageBody({ stage, teamSource = 'club', isLastStage = false }) {
  const preferEntrySeed = teamSource === 'club'
  const rawGroups = stage.groups || []
  const entries = stage.entries || []
  const groups = resolveDisplayGroups(stage, rawGroups, entries)
  const bracketLabels = independentBracketLabels(stage, groups)
  const bracketGames = stage.bracket_games || []
  const poolFormat = POOL_FORMATS.has(stage.format)
  const isRace = stage.format === 'swiss_pool_race'
  const raceThresholds = readRaceThresholds(stage.config)
  const hasGroupGames = groups.some((group) => group.games?.length)

  return (
    <div className="space-y-6">
      {groups?.length ? (
        <CollapsibleSection
          title="Groups"
          headingLevel="h3"
          collapsedLabel={`${groups.length} groups ▾`}
          bodyClassName="space-y-4"
        >
          {poolFormat ? (
            <>
              {isRace ? (
                <RaceStandings
                  groups={groups}
                  winsToAdvance={raceThresholds.winsToAdvance}
                  lossesToEliminate={raceThresholds.lossesToEliminate}
                  preferEntrySeed={preferEntrySeed}
                />
              ) : (
                <PoolStandings
                  groups={groups}
                  tiebreakers={stage.config?.tiebreakers}
                  advancementRules={stage.advancement_rules}
                  isLastStage={isLastStage}
                />
              )}
              {hasGroupGames ? (
                <PanelColumns gridClassName="gap-4 xl:grid-cols-2" columnClassName="space-y-4">
                  {groups.map((group) =>
                    group.games?.length ? (
                      <SeriesView
                        key={`${group.id}-games`}
                        games={group.games}
                        title={`${group.name} Games`}
                        collapsibleGames
                        collapsibleSection
                      />
                    ) : null,
                  )}
                </PanelColumns>
              ) : null}
            </>
          ) : (
            <PanelColumns gridClassName="gap-4 xl:grid-cols-2" columnClassName="space-y-4">
              {groups.map((group) => (
                <CollapsibleSection
                  key={group.id}
                  title={group.name}
                  subtitle={group.subtitleHint || `${group.entries?.length || 0} entries`}
                  collapsedLabel={`${group.entries?.length || 0} entries ▾`}
                  className="border border-rule bg-paper-raised p-4"
                  bodyClassName="space-y-4"
                >
                  <DataTable
                    rows={group.entries || []}
                    emptyText="No entries assigned."
                    columns={[
                      {
                        key: 'team',
                        header: 'Club',
                        render: (row) => <TeamMark team={row.team} size="xs" showName link />,
                      },
                      { key: 'seed', header: 'Seed' },
                      { key: 'status', header: 'Status', render: (row) => <PillBadge value={row.status} /> },
                    ]}
                  />
                </CollapsibleSection>
              ))}
            </PanelColumns>
          )}
        </CollapsibleSection>
      ) : null}

      {entries?.length ? (
        <CollapsibleSection
          title="Bracket entrants"
          headingLevel="h3"
          collapsedLabel={`${entries.length} teams ▾`}
          bodyClassName="space-y-4"
        >
          <EntrantGrid
            entries={entries}
            emptyText="No entries."
            stageFormat={stage.format}
            stageStatus={stage.status}
            preferEntrySeed={preferEntrySeed}
          />
        </CollapsibleSection>
      ) : null}

      {!poolFormat && bracketGames?.length ? (
        <CollapsibleSection title="Bracket" headingLevel="h3" collapsedLabel="Bracket ▾" bodyClassName="space-y-4">
          <BracketView
            games={bracketGames}
            preferChartView
            bracketLabels={bracketLabels}
            seedByTeamId={seedByTeamIdFromEntries(entries, preferEntrySeed)}
            lossesByTeamId={lossesByTeamIdFromEntries(entries)}
            higherSeedOnTop={preferEntrySeed}
          />
        </CollapsibleSection>
      ) : null}
    </div>
  )
}

function AlmanacStagePanel({ stage, tournament, isLastStage = false }) {
  const title = qualifyingStageTitle(stage, tournament)
  return (
    <Panel
      id={`stage-${stage.stage_number}`}
      title={title}
      subtitle={`${statusLabel(stage.format)} | ${statusLabel(stage.status)} | ${formatEntrantCount(stage.entry_count, stage.entry_count_source)}`}
      collapsedLabel={`${title} ▾`}
      action={
        <div className="flex flex-wrap gap-2">
          <PillBadge label="Teams" value={formatEntrantCount(stage.entry_count, stage.entry_count_source)} tone="accent" />
          <PillBadge label="Format" value={stage.format} tone="accent" />
          <PillBadge label="Status" value={stage.status} />
        </div>
      }
    >
      <AlmanacStageBody stage={stage} teamSource={tournament?.team_source || 'club'} isLastStage={isLastStage} />
    </Panel>
  )
}

function LeaderTable({ title, leadersByStat, statLabels }) {
  const statKeys = Object.keys(leadersByStat || {})
  if (!statKeys.length) {
    return null
  }
  return (
    <Panel title={title} subtitle="Top five by category at season/tournament end.">
      <div className="grid gap-6 lg:grid-cols-3">
        {statKeys.map((stat) => (
          <div key={stat} className="space-y-2">
            <h3 className="text-sm font-semibold uppercase tracking-wide text-ink-muted">
              {statLabels[stat] || stat}
            </h3>
            <ol className="space-y-2">
              {(leadersByStat[stat] || []).map((row, index) => (
                <li key={`${stat}-${row.player_id}-${index}`} className="flex items-center justify-between gap-3 text-sm">
                  <span className="text-ink-faint">{index + 1}.</span>
                  <EntityLink type="player" id={row.player_id} className="min-w-0 flex-1 truncate">
                    {row.player_name}
                  </EntityLink>
                  <span className="font-mono text-ink-muted">{formatDecimal(row[stat], stat.includes('era') ? 2 : 3)}</span>
                </li>
              ))}
            </ol>
          </div>
        ))}
      </div>
    </Panel>
  )
}

function AwardsPanel({ awards }) {
  if (!awards?.length) {
    return null
  }
  return (
    <Panel title="Season awards" subtitle="Published honor roll with transparent scoring weights.">
      <DataTable
        rows={awards}
        emptyText="No awards published."
        columns={[
          {
            key: 'award',
            header: 'Award',
            render: (row) => row.award_label || row.award_type,
          },
          {
            key: 'player',
            header: 'Player',
            render: (row) =>
              row.player_id ? (
                <EntityLink type="player" id={row.player_id}>
                  {row.player_name || `Player ${row.player_id}`}
                </EntityLink>
              ) : (
                '—'
              ),
          },
          {
            key: 'team',
            header: 'Club',
            render: (row) =>
              row.team ? (
                <span className="inline-flex items-center gap-2">
                  <TeamMark team={row.team} size="xs" />
                  <EntityLink type="team" id={row.team.id}>
                    {row.team.abbreviation || `${row.team.name} ${row.team.nick_name}`}
                  </EntityLink>
                </span>
              ) : (
                '—'
              ),
          },
          {
            key: 'score',
            header: 'Score',
            render: (row) =>
              row.formula_snapshot?.score != null ? formatDecimal(row.formula_snapshot.score, 1) : '—',
          },
        ]}
      />
      <p className="mt-3 text-xs leading-relaxed text-ink-muted">
        Scores use OPS+/ERA+, schedule-scaled PA/IP mins, and team finish bonuses. Full weight tables are on
        the awards API (`/api/awards/formulas`).
      </p>
    </Panel>
  )
}

function LeagueAlmanacView({ data }) {
  const champion = data.champion
  return (
    <div className="space-y-6">
      <PageHeader
        showBack
        backFallback="/history"
        eyebrow="League Almanac"
        title={`${data.league_name} · ${data.season}`}
        subtitle="Archived end-of-season summary — standings, champion, awards, and statistical leaders."
        meta={[
          { label: 'Season', value: String(data.season), tone: 'accent' },
          { label: 'Teams', value: String(data.standings?.length || 0) },
        ]}
        actions={
          <Link
            to={`/leagues/${data.league_id}?season=${data.season}`}
            className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-link hover:text-link-hover"
          >
            League page
          </Link>
        }
      />

      <StatGrid
        items={[
          { label: 'Champion', value: champion ? `${champion.name} ${champion.nick_name}` : '—', help: champion?.abbreviation },
          { label: 'Record', value: champion ? formatRecord(champion.wins, champion.losses) : '—' },
          { label: 'Finish', value: champion?.final_standing ?? '—' },
          { label: 'Awards', value: String(data.awards?.length || 0), help: 'Published honor roll' },
        ]}
      />

      {champion ? (
        <Panel title="Champion" subtitle="League #1 finisher at season end.">
          <div className="flex items-center gap-3">
            <TeamMark team={champion} size="lg" />
            <div>
              <EntityLink type="team" id={champion.id} className="text-lg font-semibold text-ink">
                {`${champion.name} ${champion.nick_name}`}
              </EntityLink>
              <p className="text-sm text-ink-muted">
                {formatRecord(champion.wins, champion.losses)} · <CityText>{champion.city}</CityText>, {champion.country}
              </p>
            </div>
          </div>
        </Panel>
      ) : null}

      <AwardsPanel awards={data.awards} />

      <Panel title="Final standings" subtitle="Frozen end-of-season table.">
        <DataTable
          rows={data.standings || []}
          emptyText="No standings archived."
          sortable
          defaultSort={{ key: 'final_standing', direction: 'asc' }}
          columns={[
            LIST_ABBR_COLUMN,
            LIST_TEAM_COLUMN,
            LIST_CITY_COLUMN,
            LIST_REGION_COLUMN,
            LIST_COUNTRY_COLUMN,
            { key: 'record', header: 'Record', render: (row) => formatRecord(row.wins, row.losses) },
            STANDINGS_WIN_PCT_COLUMN,
            { key: 'final_standing', header: 'Finish' },
            { key: 'movement', header: 'Movement', render: (row) => row.movement || '—' },
          ]}
        />
      </Panel>

      <LeaderTable
        title="Batting leaders"
        leadersByStat={data.batting_leaders}
        statLabels={{ ops_plus: 'OPS+', avg: 'AVG', hr: 'HR' }}
      />
      <LeaderTable
        title="Pitching leaders"
        leadersByStat={data.pitching_leaders}
        statLabels={{ era_plus: 'ERA+', w: 'W', so: 'SO' }}
      />

      {(data.stats_availability_notes || []).length ? (
        <Panel
          title="Expanded stats availability"
          subtitle="Counting stats added in SIM-245 — historical games may show N/A for non-derivable fields."
        >
          <ul className="list-disc space-y-1 pl-5 text-sm text-ink-muted">
            {data.stats_availability_notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </Panel>
      ) : null}

      <p className="text-xs leading-relaxed text-ink-muted">
        Run environment note: season totals reflect home parks (factors indexed to 100). They are
        not fully park-adjusted career lines.
      </p>
    </div>
  )
}

function TournamentAlmanacView({ data }) {
  const champion = data.champion
  const stages = data.stages || []
  const maxStageNumber = stages.reduce(
    (max, stage) => Math.max(max, Number(stage.stage_number) || 0),
    0,
  )
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={data.type === 'gac' ? 'GAC Almanac' : 'Tournament Almanac'}
        title={`${data.name} · ${data.season}`}
        subtitle="Archived tournament edition — champion, stage results, awards, and statistical leaders."
        meta={[
          { label: 'Season', value: String(data.season), tone: 'accent' },
          { label: 'Type', value: data.type || '—' },
          { label: 'Stages', value: String(stages.length || 0) },
        ]}
        actions={
          <Link
            to={`/tournaments/${data.tournament_id}`}
            className="rounded-xl border border-rule bg-paper px-3 py-2 text-sm text-link hover:text-link-hover"
          >
            Tournament page
          </Link>
        }
      />

      {champion ? (
        <Panel title="Champion" subtitle="Tournament winner.">
          <div className="flex items-center gap-3">
            <TeamMark team={champion} size="lg" />
            <EntityLink type="team" id={champion.id} className="text-lg font-semibold text-ink">
              {`${champion.name} ${champion.nick_name}`}
            </EntityLink>
          </div>
        </Panel>
      ) : null}

      <AwardsPanel awards={data.awards} />

      {(data.top_four || []).length ? (
        <Panel title="Final standings" subtitle="Top-four finishers for this edition.">
          <DataTable
            rows={data.top_four}
            emptyText="No finishers recorded."
            columns={[
              LIST_ABBR_COLUMN,
              LIST_TEAM_COLUMN,
              { key: 'place', header: 'Place', render: (row) => (row.tied ? `T${row.place}` : row.place) },
            ]}
          />
        </Panel>
      ) : null}

      {stages.length ? (
        <Panel title="Stage results" subtitle="Jump to a completed stage — groups, pools, and brackets.">
          <nav className="flex flex-wrap gap-2" aria-label="Stage results">
            {stages.map((stage) => (
              <a
                key={stage.id || stage.stage_number}
                href={`#stage-${stage.stage_number}`}
                className="rounded border border-rule px-3 py-1.5 text-sm text-link hover:border-link/50 hover:text-link-hover"
              >
                {qualifyingStageTitle(stage, data)}
              </a>
            ))}
          </nav>
        </Panel>
      ) : null}

      {stages.map((stage) => (
        <AlmanacStagePanel
          key={stage.id || stage.stage_number}
          stage={stage}
          tournament={data}
          isLastStage={Number(stage.stage_number) === maxStageNumber}
        />
      ))}

      <LeaderTable
        title="Batting leaders"
        leadersByStat={data.batting_leaders}
        statLabels={{ ops_plus: 'OPS+', avg: 'AVG', hr: 'HR' }}
      />
      <LeaderTable
        title="Pitching leaders"
        leadersByStat={data.pitching_leaders}
        statLabels={{ era_plus: 'ERA+', w: 'W', so: 'SO' }}
      />
      {(data.stats_availability_notes || []).length ? (
        <Panel
          title="Expanded stats availability"
          subtitle="Counting stats added in SIM-245 — historical games may show N/A for non-derivable fields."
        >
          <ul className="list-disc space-y-1 pl-5 text-sm text-ink-muted">
            {data.stats_availability_notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </Panel>
      ) : null}
    </div>
  )
}

function isUsableAlmanac(data) {
  if (!data || typeof data !== 'object') {
    return false
  }
  if (data.kind === 'tournament') {
    return Boolean(data.champion || (data.top_four || []).length)
  }
  return Boolean((data.standings || []).length)
}

function Almanac() {
  const { leagueId, season, tournamentId } = useParams()
  const leaguePath = leagueId && season ? `/api/almanac/league/${leagueId}/season/${season}` : null
  const tournamentPath = tournamentId ? `/api/almanac/tournament/${tournamentId}` : null
  const query = useJson(leaguePath || tournamentPath)

  if (query.loading && !query.data) {
    return <LoadingState label="Loading almanac archive..." />
  }

  if (query.error) {
    return <ErrorState error={query.error} onRetry={() => query.reload()} />
  }

  if (!query.data || !isUsableAlmanac(query.data)) {
    return (
      <ErrorState
        error={
          new Error(
            'Almanac archive is missing or incomplete for this league/season. Try History after confirming offseason, or reload in a moment.',
          )
        }
        onRetry={() => query.reload()}
      />
    )
  }

  return query.data.kind === 'tournament' ? (
    <TournamentAlmanacView data={query.data} />
  ) : (
    <LeagueAlmanacView data={query.data} />
  )
}

export default Almanac
