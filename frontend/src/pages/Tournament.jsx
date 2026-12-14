/*
 * FILE GUIDE — Tournament.jsx
 * What this is: Tournament list and detail with brackets and berths.
 * What the user sees: Bracket view, pools, stages, and per-tournament berths.
 * API endpoints: GET/DELETE /api/tournaments, POST /api/tournaments/:id/restart,
 *   GET /api/tournaments/:id/timeline, stage games via /api/tournaments/:id/stages/:n,
 *   /api/qualifiers/:season
 */
// --- Section: Imports ---
import { useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel, PanelColumns, StatGrid } from '../components/AppSection.jsx'
import AuthoringNextStrip from '../components/AuthoringNextStrip.jsx'
import BracketView from '../components/BracketView.jsx'
import { lossesByTeamIdFromEntries } from '../lib/bracketLayout.js'
import {
  bracketSeedingCaption,
  seedByTeamIdFromEntries,
  seedLabelByTeamIdFromEntries,
} from '../lib/seedDisplay.js'
import { BRACKET_TIPS } from '../lib/gameplayFieldTips.js'
import CollapsibleSection from '../components/CollapsibleSection.jsx'
import DataTable from '../components/DataTable.jsx'
import EntrantGrid from '../components/EntrantGrid.jsx'
import EditButton from '../components/EditButton.jsx'
import LogoBadge from '../components/LogoBadge.jsx'
import PillBadge from '../components/PillBadge.jsx'
import SeasonTimelineChart from '../components/SeasonTimelineChart.jsx'
import TeamMark from '../components/TeamMark.jsx'
import TournamentBerthsTable from '../components/TournamentBerthsPanel.jsx'
import PoolStandings from '../components/PoolStandings.jsx'
import RaceStandings from '../components/RaceStandings.jsx'
import SeriesView from '../components/SeriesView.jsx'
import { SelectInput, StatusBanner, useConfirmDialog } from '../components/AuthoringKit.jsx'
import YouthRosterPanel from '../components/YouthRosterPanel.jsx'
import { deleteJson, useApiAction, useJson } from '../lib/api.js'
import { readRaceThresholds } from '../lib/raceBoard.js'
import { qualifyingStageTitle, qualifyingTiebreakerNotes } from '../lib/qualifyingTiebreakers.js'
import { orderDirectoryRows } from '../lib/seasonEvents.js'
import {
  BIG_XII_FAMILY_PATH_KEY,
  familyLadderNeighbors,
  formatEntrantCount,
  tournamentAbbreviationLabel,
  tournamentAgeBandLabel,
  tournamentHubScope,
  tournamentTypeLabel,
  TOURNAMENT_HUB_SCOPES,
  WBL_FAMILY_KEY,
} from '../lib/tournamentAuthoring.js'
import { statusLabel } from '../lib/format.js'
import { tournamentNextActions } from '../lib/authoringNext.js'

function hostMetaItems(data) {
  const sites = (data.host_sites || []).filter((site) => site?.label)
  if (sites.length > 1) {
    return sites.map((site, index) => ({
      label: site.stage_name ? `Host ${index + 1} · ${site.stage_name}` : `Host ${index + 1}`,
      value: site.label,
      tone: 'accent',
      ...(site.ballpark_id
        ? { to: `/parks/${site.ballpark_id}`, title: 'Open host ballpark' }
        : {}),
    }))
  }
  const single = sites[0]
  if (single?.label || data.host_site) {
    return [{
      label: single?.stage_name ? `Host · ${single.stage_name}` : 'Host',
      value: single?.label || data.host_site,
      tone: 'accent',
      ...(single?.ballpark_id || data.host_ballpark_id
        ? {
            to: `/parks/${single?.ballpark_id || data.host_ballpark_id}`,
            title: 'Open host ballpark',
          }
        : {}),
    }]
  }
  return []
}

/**
 * For independent multi-bracket / by_source_group stages, TournamentGroup rows
 * often exist as named shells (Group A–P) while all entries sit at stage level
 * (group_id null). Map contiguous seed ranges onto those shells so the Groups
 * panel is not empty ghosts; hide shells when there is nothing to map.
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

/**
 * Labels for independent BracketView sections (prefer authored group names).
 */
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

/**
 * React component: Delete Tournament Button.
 */
function DeleteTournamentButton({ tournament, onDeleted, compact = false }) {
  const deleteAction = useApiAction((id) => deleteJson(`/api/tournaments/${id}`))
  const { requestConfirm, confirmDialog } = useConfirmDialog()

  async function handleDelete(event) {
    event.preventDefault()
    event.stopPropagation()

    const confirmed = await requestConfirm({
      title: 'Delete tournament?',
      message:
        `Delete "${tournament.name}"?\n\nThis removes the tournament, its stages, bracket games, and linked game records. This cannot be undone.`,
      confirmLabel: 'Delete',
      tone: 'danger',
    })
    if (!confirmed) {
      return
    }

    try {
      await deleteAction.execute(tournament.id)
      onDeleted?.()
    } catch {
      // error shown via deleteAction.error in parent if needed
    }
  }

  return (
    <>
      <button
        type="button"
        onClick={handleDelete}
        disabled={deleteAction.loading}
        className={
          compact
            ? 'border border-danger/40 bg-danger-soft px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.16em] text-danger transition hover:border-danger disabled:opacity-50'
            : 'inline-flex border border-danger/40 bg-danger-soft px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-danger transition hover:border-danger disabled:opacity-50'
        }
      >
        {deleteAction.loading ? 'Deleting…' : 'Delete'}
      </button>
      {confirmDialog}
    </>
  )
}

function tournamentHubPageCopy(scope) {
  if (scope === 'playoffs') {
    return {
      eyebrow: 'Club Leagues',
      title: 'Playoffs',
      subtitle: 'League postseason tournaments.',
      emptyText: 'No playoffs found.',
    }
  }
  if (scope === 'club') {
    return {
      eyebrow: 'Club Leagues',
      title: 'Club Tournaments',
      subtitle: 'Cups, GAC, and other club competitions outside league playoffs.',
      emptyText: 'No club tournaments found.',
    }
  }
  if (scope === 'national') {
    return {
      eyebrow: 'National Teams',
      title: 'National Team Tournaments',
      subtitle: 'International competitions for national teams.',
      emptyText: 'No national team tournaments found.',
    }
  }
  return {
    eyebrow: 'Tournament Hub',
    title: 'Tournaments',
    subtitle: 'Every tracked international, postseason, and championship competition.',
    emptyText: 'No tournaments found.',
  }
}

/**
 * React component: Tournament List.
 */
function TournamentList() {
  const [searchParams] = useSearchParams()
  const [ageBand, setAgeBand] = useState('')
  const scope = searchParams.get('scope')
  const hubCopy = tournamentHubPageCopy(scope)
  const tournaments = useJson('/api/tournaments')
  const scopedTournaments = useMemo(() => {
    const rows = tournaments.data || []
    if (!TOURNAMENT_HUB_SCOPES.includes(scope)) {
      return rows
    }
    return rows.filter((row) => tournamentHubScope(row) === scope)
  }, [tournaments.data, scope])
  const sortedTournaments = useMemo(
    () => [...scopedTournaments].sort((left, right) => {
      const leftOrder = left.runtime_order
      const rightOrder = right.runtime_order
      if (Array.isArray(leftOrder) && Array.isArray(rightOrder)) {
        const leftSeason = leftOrder[0] ?? 0
        const rightSeason = rightOrder[0] ?? 0
        if (leftSeason !== rightSeason) {
          return rightSeason - leftSeason
        }
        for (let index = 1; index < Math.max(leftOrder.length, rightOrder.length); index += 1) {
          const leftValue = leftOrder[index] ?? 0
          const rightValue = rightOrder[index] ?? 0
          if (leftValue !== rightValue) {
            return leftValue < rightValue ? -1 : 1
          }
        }
        return 0
      }
      const seasonDiff = (right.season || 0) - (left.season || 0)
      if (seasonDiff !== 0) {
        return seasonDiff
      }
      return (left.id || 0) - (right.id || 0)
    }),
    [scopedTournaments],
  )
  const visibleTournaments = useMemo(() => {
    const rows = orderDirectoryRows(sortedTournaments)
    if (!ageBand) return rows
    return rows.filter((row) => row.age_band === ageBand)
  }, [sortedTournaments, ageBand])
  if (tournaments.loading && !tournaments.data) {
    return <LoadingState label="Loading tournament directory..." />
  }

  if (tournaments.error) {
    return <ErrorState error={tournaments.error} onRetry={tournaments.reload} />
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={hubCopy.eyebrow}
        title={hubCopy.title}
        subtitle={hubCopy.subtitle}
        meta={[{ label: 'Events', value: String(visibleTournaments.length), tone: 'accent' }]}
        actions={
          <Link
            to="/create-tournament"
            className="inline-flex border border-link bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-link transition hover:bg-paper-deep"
          >
            Create tournament
          </Link>
        }
      />

      <Panel
        title="Competition Directory"
        subtitle="Listed in play order. Open a tournament to inspect stages, groups, and brackets."
        action={
          <SelectInput value={ageBand} onChange={(event) => setAgeBand(event.target.value)} aria-label="Age band">
            <option value="">All age bands</option>
            <option value="u18">U18</option>
            <option value="u21">U21</option>
          </SelectInput>
        }
      >
        <DataTable
          rows={visibleTournaments}
          emptyText={hubCopy.emptyText}
          columns={[
            {
              key: 'name',
              header: 'Tournament',
              render: (row) => (
                <Link to={row.directory_href || `/tournaments/${row.id}`} className="flex min-w-0 items-center gap-2.5 transition hover:text-link-hover">
                  <LogoBadge entity={row} size="xs" shape="rounded-lg" />
                  <span className="font-semibold text-link">{row.name}</span>
                </Link>
              ),
            },
            {
              key: 'abbreviation',
              header: 'Abbr',
              render: (row) => {
                const label = tournamentAbbreviationLabel(row)
                return label && label !== '—' ? <PillBadge value={label} tone="accent" /> : '—'
              },
            },
            { key: 'season', header: 'Season' },
            {
              key: 'prestige',
              header: 'Prestige',
              sortAccessor: (row) => row.prestige ?? 0,
              render: (row) => (row.prestige != null ? String(row.prestige) : '—'),
            },
            {
              key: 'type',
              header: 'Type',
              render: (row) => <PillBadge value={tournamentTypeLabel(row)} tone="accent" />,
            },
            {
              key: 'age_band',
              header: 'Age',
              render: (row) => {
                const label = tournamentAgeBandLabel(row.age_band)
                return label ? <PillBadge value={label} tone="accent" /> : '—'
              },
            },
            {
              key: 'total_entrants',
              header: 'Teams',
              render: (row) => formatEntrantCount(row.total_entrants, row.entrant_count_source),
            },
            { key: 'stage_count', header: 'Stages' },
            {
              key: 'champion',
              header: 'Champion',
              render: (row) => {
                const winner = row.champion
                if (!winner?.team_id) {
                  return '—'
                }
                return (
                  <TeamMark
                    team={{
                      ...winner,
                      id: winner.team_id,
                      is_national: winner.is_national ?? row.team_source === 'national',
                    }}
                    size="xs"
                    showName
                    link
                  />
                )
              },
            },
            {
              key: 'most_titles',
              header: 'Most Titles',
              render: (row) => {
                const winner = row.winner_summary?.most_common_winner
                if (!winner?.team_id) {
                  return '—'
                }
                return (
                  <span className="inline-flex min-w-0 items-center gap-2">
                    <TeamMark
                      team={{
                        ...winner,
                        id: winner.team_id,
                        is_national: winner.is_national ?? row.team_source === 'national',
                      }}
                      size="xs"
                      showName
                      link
                    />
                    <span className="shrink-0 text-ink-muted">({winner.count})</span>
                  </span>
                )
              },
            },
            { key: 'status', header: 'Status', render: (row) => <PillBadge value={row.status} /> },
            {
              key: 'actions',
              header: '',
              render: (row) => (
                row.family_rollup ? null : (
                  <div className="flex flex-wrap gap-2">
                    <EditButton to={`/tournaments/${row.id}/edit`} compact />
                    <DeleteTournamentButton tournament={row} compact onDeleted={tournaments.reload} />
                  </div>
                )
              ),
            },
          ]}
        />
      </Panel>
    </div>
  )
}

/**
 * Stage body — mounts only when the stage Panel is expanded, so large game
 * trees are fetched on demand via the stage endpoint.
 */
function TournamentStageBody({ tournamentId, stage, teamSource = 'club', isLastStage = false }) {
  const preferEntrySeed = teamSource === 'club'
  const stageDetail = useJson(`/api/tournaments/${tournamentId}/stages/${stage.stage_number}`, {
    deps: [tournamentId, stage.stage_number],
  })
  const live = stageDetail.data || stage
  const rawGroups = live.groups || stage.groups || []
  const entries = live.entries || stage.entries || []
  const stageForDisplay = { ...stage, ...live, config: live.config || stage.config }
  const groups = resolveDisplayGroups(stageForDisplay, rawGroups, entries)
  const tiebreakerNotes = qualifyingTiebreakerNotes(stageForDisplay)
  const bracketLabels = independentBracketLabels(stageForDisplay, groups)
  const bracketGames = live.bracket_games || []
  const gamesLoading = stageDetail.loading && !stageDetail.data
  const stageFormat = stageForDisplay.format
  const poolFormat = stageFormat === 'pool_play' || stageFormat === 'swiss' || stageFormat === 'swiss_pool_race' || stageFormat === 'round_robin'
  const isRace = stageFormat === 'swiss_pool_race'
  const raceThresholds = readRaceThresholds(stageForDisplay.config)
  const hasGroupGames = groups.some((group) => group.games?.length)
  const expectsGames =
    Boolean(stage.game_count || stage.bracket_game_count) ||
    groups.some((group) => group.game_count) ||
    stage.games_included === false

  return (
    <div className="space-y-6">
      {stage.advancement_rules?.length ? (
        <CollapsibleSection
          title="Advancement rules"
          headingLevel="h3"
          collapsedLabel="Advancement rules ▾"
          bodyClassName="space-y-2"
        >
          <ul className="space-y-2 text-sm leading-6 text-ink-muted">
            {stage.advancement_rules.map((rule) => (
              <li key={rule.id} className="border border-rule bg-paper-deep px-3 py-2">
                {rule.description || `${rule.qualifier_type} · ${rule.spots} spots`}
              </li>
            ))}
          </ul>
        </CollapsibleSection>
      ) : null}

      {tiebreakerNotes.length ? (
        <ul className="space-y-2 text-sm leading-6 text-ink-muted">
          {tiebreakerNotes.map((note) => (
            <li key={note.key} className="border border-rule bg-paper-deep px-3 py-2">
              <span className="font-semibold text-ink">{note.name}</span> <PillBadge value={note.status} /> {note.text}
            </li>
          ))}
        </ul>
      ) : null}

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
                  tiebreakers={stageForDisplay.config?.tiebreakers}
                  advancementRules={stageForDisplay.advancement_rules}
                  isLastStage={isLastStage}
                />
              )}
              {gamesLoading && expectsGames ? <LoadingState label="Loading group games..." /> : null}
              {stageDetail.error ? <ErrorState error={stageDetail.error} onRetry={stageDetail.reload} /> : null}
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
                  subtitle={
                    group.subtitleHint ||
                    `${group.entries?.length || 0} entries`
                  }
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
                      { key: 'seed', header: 'Seed', title: BRACKET_TIPS.seeds, tip: BRACKET_TIPS.seeds },
                      { key: 'status', header: 'Status', render: (row) => <PillBadge value={row.status} /> },
                    ]}
                  />
                  {group.games?.length ? (
                    <SeriesView games={group.games} title="Group Games" collapsibleGames collapsibleSection />
                  ) : null}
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

      {gamesLoading && (expectsGames || !poolFormat) && !bracketGames.length ? (
        <LoadingState label="Loading bracket..." />
      ) : null}
      {stageDetail.error && !poolFormat ? (
        <ErrorState error={stageDetail.error} onRetry={stageDetail.reload} />
      ) : null}

      {!poolFormat && bracketGames?.length ? (
        <CollapsibleSection
          title="Bracket"
          headingLevel="h3"
          collapsedLabel="Bracket ▾"
          bodyClassName="space-y-4"
        >
          <BracketView
            games={bracketGames}
            preferChartView
            bracketLabels={bracketLabels}
            seedByTeamId={seedByTeamIdFromEntries(entries, preferEntrySeed)}
            seedLabelByTeamId={seedLabelByTeamIdFromEntries(entries)}
            lossesByTeamId={lossesByTeamIdFromEntries(entries)}
            higherSeedOnTop={preferEntrySeed}
            seedingCaption={bracketSeedingCaption(stageForDisplay.config)}
          />
        </CollapsibleSection>
      ) : null}

      {!groups?.length && !bracketGames?.length && !entries?.length && !tiebreakerNotes.length && !gamesLoading ? (
        <EmptyState
          title="Stage not populated yet"
          description="Teams and games appear when the calendar reaches this event and simulation assembles entries for this stage."
        />
      ) : null}
    </div>
  )
}

/**
 * React component: one tournament stage panel (header always; body on expand).
 */
function TournamentStagePanel({ tournamentId, stage, teamSource = 'club', isLastStage = false, tournament = null }) {
  const title = qualifyingStageTitle(stage, tournament)
  return (
    <Panel
      title={title}
      subtitle={`${statusLabel(stage.format)} | ${statusLabel(stage.status)} | ${formatEntrantCount(stage.entry_count, stage.entry_count_source)}`}
      collapsedLabel={`${title} ▾`}
      action={
        <div className="flex flex-wrap gap-2">
          <PillBadge label="Teams" value={formatEntrantCount(stage.entry_count, stage.entry_count_source)} tone="accent" />
          <PillBadge label="Format" value={stage.format} tone="accent" />
          <PillBadge label="Status" value={stage.status} />
          {stage.current_bracket_round ? <PillBadge label="Round" value={String(stage.current_bracket_round)} /> : null}
        </div>
      }
    >
      <TournamentStageBody
        tournamentId={tournamentId}
        stage={stage}
        teamSource={teamSource}
        isLastStage={isLastStage}
      />
    </Panel>
  )
}

/**
 * React component: Tournament Detail.
 */
const ladderNavClassName =
  'inline-flex border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep'
const ladderNavDisabledClassName =
  'inline-flex cursor-not-allowed border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink-faint opacity-40'

function TournamentDetail() {
  const navigate = useNavigate()
  const location = useLocation()
  const { tournamentId } = useParams()
  const tournament = useJson(`/api/tournaments/${tournamentId}`, { deps: [tournamentId] })
  const timeline = useJson(`/api/tournaments/${tournamentId}/timeline`, { deps: [tournamentId] })
  const inboundBerths = useJson(`/api/tournaments/${tournamentId}/inbound-qualifiers`, { deps: [tournamentId] })
  const outboundBerths = useJson(`/api/tournaments/${tournamentId}/qualifiers`, { deps: [tournamentId] })
  const familyHubPath =
    tournament.data?.family_key === WBL_FAMILY_KEY &&
    tournament.data?.family_tier != null &&
    tournament.data?.season != null
      ? `/api/tournaments/families/${BIG_XII_FAMILY_PATH_KEY}?season=${tournament.data.season}`
      : null
  const familyHub = useJson(familyHubPath, {
    enabled: Boolean(familyHubPath),
    deps: [familyHubPath],
  })

  useEffect(() => {
    if (location.hash !== '#berths') return
    document.getElementById('berths')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [location.hash, tournament.data, inboundBerths.data, outboundBerths.data])

  function reloadBerths() {
    inboundBerths.reload()
    outboundBerths.reload()
  }

  if (tournament.loading && !tournament.data) {
    return <LoadingState label="Loading tournament file..." />
  }

  if (tournament.error) {
    return <ErrorState error={tournament.error} onRetry={tournament.reload} />
  }

  if (!tournament.data) {
    return <EmptyState title="Tournament missing" description="The requested tournament could not be found." />
  }

  const winnerSummary = tournament.data.winner_summary
  const editionChampion = tournament.data.champion
  const showLadderNav =
    tournament.data.family_key === WBL_FAMILY_KEY &&
    tournament.data.family_tier != null &&
    Boolean(familyHub.data)
  const ladderNeighbors = showLadderNav
    ? familyLadderNeighbors(tournament.data, familyHub.data?.events || [])
    : { up: null, down: null }

  return (
    <div className="space-y-6">
      <AuthoringNextStrip kind="tournament" actions={tournamentNextActions(tournamentId)} />
      {tournament.data.host_conflict_warning ? (
        <StatusBanner
          tone="warning"
          title="Host park calendar conflict"
          message={tournament.data.host_conflict_warning}
        />
      ) : null}

      <PageHeader
        showBack
        backFallback="/calendar"
        eyebrow="Tournament Detail"
        title={tournament.data.name}
        subtitle={`${statusLabel(tournament.data.type)} competition.${tournament.data.age_band ? ` ${String(tournament.data.age_band).toUpperCase()}.` : ''}`}
        meta={[
          { label: 'Season', value: String(tournament.data.season), tone: 'accent' },
          {
            label: 'Prestige',
            value: String(tournament.data.prestige ?? 5),
            tone: 'accent',
          },
          {
            label: 'Teams',
            value: formatEntrantCount(tournament.data.total_entrants, tournament.data.entrant_count_source),
            tone: tournament.data.total_entrants ? 'accent' : undefined,
          },
          { label: 'Type', value: tournament.data.type },
          { label: 'Status', value: tournament.data.status },
          ...hostMetaItems(tournament.data),
          ...(tournament.data.league_id && tournament.data.league_name
            ? [{
                label: 'League',
                value: tournament.data.league_name,
                to: `/leagues/${tournament.data.league_id}`,
                title: `Open ${tournament.data.league_name}`,
                tone: 'accent',
              }]
            : tournament.data.league_name
              ? [{ label: 'League', value: tournament.data.league_name }]
              : []),
          ...(editionChampion
            ? [{
                label: 'Champion',
                value: editionChampion.team_name,
                ...(editionChampion.team_id
                  ? {
                      to: `/teams/${editionChampion.team_id}`,
                      title: `Open ${editionChampion.team_name}`,
                    }
                  : {}),
              }]
            : []),
          ...(winnerSummary?.most_common_winner
            ? [{
                label: 'Most Titles',
                value: `${winnerSummary.most_common_winner.team_name} (${winnerSummary.most_common_winner.count})`,
                ...(winnerSummary.most_common_winner.team_id
                  ? {
                      to: `/teams/${winnerSummary.most_common_winner.team_id}`,
                      title: `Open ${winnerSummary.most_common_winner.team_name}`,
                    }
                  : {}),
              }]
            : []),
        ]}
        actions={
          <div className="flex flex-wrap gap-2">
            {showLadderNav ? (
              <>
                {ladderNeighbors.up ? (
                  <Link
                    to={`/tournaments/${ladderNeighbors.up.id}`}
                    className={ladderNavClassName}
                    title={ladderNeighbors.up.name || 'One table up'}
                  >
                    Up
                  </Link>
                ) : (
                  <span className={ladderNavDisabledClassName} aria-disabled="true" title="Top of the ladder">
                    Up
                  </span>
                )}
                {ladderNeighbors.down ? (
                  <Link
                    to={`/tournaments/${ladderNeighbors.down.id}`}
                    className={ladderNavClassName}
                    title={ladderNeighbors.down.name || 'One table down'}
                  >
                    Down
                  </Link>
                ) : (
                  <span className={ladderNavDisabledClassName} aria-disabled="true" title="Bottom of the ladder">
                    Down
                  </span>
                )}
              </>
            ) : null}
            {tournament.data.status === 'complete' ? (
              <Link
                to={`/almanac/tournament/${tournamentId}`}
                className="inline-flex border border-warning/40 bg-warning-soft px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-warning transition hover:border-warning"
              >
                Edition almanac
              </Link>
            ) : null}
            {tournament.data.league_id ? (
              <Link
                to={`/leagues/${tournament.data.league_id}`}
                className="inline-flex border border-link bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-link transition hover:bg-paper-deep"
              >
                {tournament.data.league_name ? `View ${tournament.data.league_name}` : 'View league'}
              </Link>
            ) : null}
            <EditButton to={`/tournaments/${tournamentId}/edit`} />
          </div>
        }
      />

      {tournament.data.entry_summary ? (
        <Panel title="How teams are selected" subtitle="Entrant rules for this competition.">
          <p className="text-sm leading-7 text-ink">{tournament.data.entry_summary}</p>
          <p className="mt-3 text-xs text-ink-faint">
            Entries and games populate when the calendar reaches this event and you sim forward.{' '}
            <Link to="/calendar" className="font-semibold text-link hover:text-link-hover">
              Open the calendar
            </Link>
            .
          </p>
        </Panel>
      ) : null}

      {tournament.data.age_band ? <YouthRosterPanel tournamentId={tournamentId} /> : null}

      <StatGrid
        items={[
          {
            label: 'Total Teams',
            value: formatEntrantCount(tournament.data.total_entrants, tournament.data.entrant_count_source),
            help: 'Entrants in the opening stage (actual or configured)',
          },
          {
            label: 'Prestige',
            value: String(tournament.data.prestige ?? 5),
            help: '1–10 importance for Elo K-factor and Legacy pots',
          },
          { label: 'Stages', value: tournament.data.stages?.length || 0, help: 'Configured competitive stages' },
          { label: 'Recurring', value: tournament.data.is_recurring ? 'Yes' : 'No', help: 'Repeats across seasons' },
          {
            label: 'Cadence',
            value: tournament.data.is_recurring ? tournament.data.recurrence_years || '-' : '-',
            help: 'Years between editions — edit on the Edit tournament page',
          },
        ]}
      />

      <div className="space-y-6">
        {(tournament.data.stages || []).map((stage) => (
          <TournamentStagePanel
            key={stage.id}
            tournamentId={tournamentId}
            stage={stage}
            teamSource={tournament.data.team_source}
            tournament={tournament.data}
            isLastStage={
              Number(stage.stage_number) ===
              Math.max(...(tournament.data.stages || []).map((row) => Number(row.stage_number) || 0))
            }
          />
        ))}
      </div>

      <div id="berths" className="scroll-mt-24 space-y-6">
        <Panel
          title="Berths into this tournament"
          subtitle="Teams that qualify here from other events or leagues."
        >
          {inboundBerths.error ? (
            <ErrorState error={inboundBerths.error} onRetry={inboundBerths.reload} />
          ) : (
            <TournamentBerthsTable
              rows={inboundBerths.data || []}
              fallbackTargetSource={tournament.data.team_source}
              onAssigned={reloadBerths}
              showTarget={false}
              emptyText="No inbound berths feed this tournament."
            />
          )}
        </Panel>

        <Panel
          title="Berths from this tournament"
          subtitle="Slots this competition awards to future events."
        >
          {outboundBerths.error ? (
            <ErrorState error={outboundBerths.error} onRetry={outboundBerths.reload} />
          ) : (
            <TournamentBerthsTable
              rows={outboundBerths.data || []}
              onAssigned={reloadBerths}
              showSource={false}
              emptyText="This tournament does not award downstream berths."
            />
          )}
        </Panel>
      </div>

      <Panel
        title="Season Timeline"
        subtitle="Finishes across editions of this competition — default top 4, change depth when the bracket allows (e.g. 1 / 2 / 4 / 8)."
        className="w-full"
      >
        {timeline.loading && !timeline.data ? (
          <LoadingState label="Loading season timeline..." />
        ) : timeline.error ? (
          <ErrorState error={timeline.error} onRetry={() => timeline.reload()} />
        ) : (
          <SeasonTimelineChart
            timeline={timeline.data}
            loading={timeline.loading}
            error={timeline.error}
            onRetry={() => timeline.reload()}
          />
        )}
      </Panel>

      {tournament.data.history?.length ? (
        <Panel
          title="History"
          subtitle="Past editions of this competition. Click a row to open that year."
        >
          <DataTable
            rows={tournament.data.history}
            emptyText="No completed editions yet."
            onRowClick={(row) => {
              if (row.tournament_id && row.tournament_id !== tournament.data.id) {
                navigate(`/tournaments/${row.tournament_id}`)
              }
            }}
            columns={[
              {
                key: 'season',
                header: 'Season',
                render: (row) => (
                  <span className={row.is_current ? 'font-semibold text-link' : undefined}>
                    {row.season}
                    {row.is_current ? ' · current' : ''}
                  </span>
                ),
              },
              {
                key: 'champion',
                header: 'Champion',
                render: (row) => {
                  const finisher = row.top_four?.[0]
                  if (!finisher?.team) return '—'
                  return (
                    <span className="inline-flex items-center gap-2">
                      <TeamMark team={finisher.team} size="xs" showName link />
                      {finisher.championships ? (
                        <span className="text-xs font-semibold text-warning">({finisher.championships})</span>
                      ) : null}
                    </span>
                  )
                },
              },
              {
                key: 'runner_up',
                header: '2nd',
                render: (row) => {
                  const finisher = row.top_four?.[1]
                  return finisher?.team ? <TeamMark team={finisher.team} size="xs" showName link /> : '—'
                },
              },
              {
                key: 'third',
                header: '3rd',
                render: (row) => {
                  const finisher = row.top_four?.[2]
                  if (!finisher?.team) return '—'
                  return (
                    <span className="inline-flex items-center gap-2">
                      <TeamMark team={finisher.team} size="xs" showName link />
                      {finisher.tied ? (
                        <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-muted">T-3</span>
                      ) : null}
                    </span>
                  )
                },
              },
              {
                key: 'fourth',
                header: '4th',
                render: (row) => {
                  const finisher = row.top_four?.[3]
                  if (!finisher?.team) return '—'
                  return (
                    <span className="inline-flex items-center gap-2">
                      <TeamMark team={finisher.team} size="xs" showName link />
                      {finisher.tied ? (
                        <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-muted">T-3</span>
                      ) : null}
                    </span>
                  )
                },
              },
              {
                key: 'almanac',
                header: 'Archive',
                render: (row) => (
                  row.tournament_id ? (
                    <Link
                      to={`/almanac/tournament/${row.tournament_id}`}
                      className="text-xs text-warning hover:text-warning"
                      onClick={(event) => event.stopPropagation()}
                    >
                      Almanac
                    </Link>
                  ) : '—'
                ),
              },
            ]}
          />
        </Panel>
      ) : null}
    </div>
  )
}

/**
 * Tournament list and detail with bracket page.
 */
function Tournament() {
  const { tournamentId } = useParams()
  return tournamentId ? <TournamentDetail /> : <TournamentList />
}

export default Tournament
