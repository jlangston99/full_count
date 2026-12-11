/*
 * FILE GUIDE — Home.jsx
 * What this is: Commissioner desk — equal-weight league and tournament hub cards, mixed latest games, news.
 * What the user sees: Season masthead, live stage details first when a cup is focused, filterable hub (full season cups), scores/briefs.
 * API endpoints: GET /api/season/state, /api/leagues, /api/standings, /api/tournaments,
 *   /api/tournaments/:id (slim), /api/tournaments/:id/stages/:n (active stage games),
 *   /api/results/latest, /api/news
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, Panel } from '../components/AppSection.jsx'
import BracketView from '../components/BracketView.jsx'
import { lossesByTeamIdFromEntries } from '../lib/bracketLayout.js'
import DataTable from '../components/DataTable.jsx'
import LogoBadge from '../components/LogoBadge.jsx'
import MatchupMark from '../components/MatchupMark.jsx'
import PillBadge from '../components/PillBadge.jsx'
import PoolStandings from '../components/PoolStandings.jsx'
import RaceStandings from '../components/RaceStandings.jsx'
import StandingsGroupToggle from '../components/StandingsGroupToggle.jsx'
import StandingsGroupView from '../components/StandingsGroupView.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { getJsonCacheSaveId, useJson } from '../lib/api.js'
import { activeEventName } from '../lib/seasonEvents.js'
import { readRaceThresholds } from '../lib/raceBoard.js'
import { entityPath } from '../lib/entityPath.js'
import {
  formatRecord,
  formatSeasonHeader,
  formatSimWhen,
  getBrandGradientStyle,
  getMatchupCardStyle,
  statusLabel,
} from '../lib/format.js'
import {
  HOME_LARGE_BRACKET_SERIES,
  filterHubCards,
  homeBracketRoundFilter,
  homeBracketSeriesCount,
  isHomeBracketStage,
  isHomePoolStage,
  loadHomeHubChoice,
  pickActiveStage,
  pickPrimaryCard,
  rankHubCards,
  resolveHomeHub,
  saveHomeHubChoice,
} from '../lib/homeHub.js'
import { AbbrCell } from '../lib/listColumns.jsx'
import {
  digestBelongsToSave,
  extractGamesFromPayload,
  extractHighlightsFromPayload,
  extractLatestDigest,
  primarySimHeadline,
  summarizeSimPayload,
} from '../lib/simResults.js'
import { STANDINGS_STAT_COLUMNS } from '../lib/standingsColumns.jsx'
import { normalizeStandingsGroup, STANDINGS_GROUP_MODES } from '../lib/standings.js'

/**
 * Build a league hub card from standings rows for that league.
 */
function leagueHubCard(league, standingsRows = []) {
  const rows = standingsRows.filter((row) => row.league_id === league.id)
  const leader = [...rows].sort((left, right) => (right.win_pct || 0) - (left.win_pct || 0))[0] || null
  return {
    kind: 'league',
    id: league.id,
    name: league.name,
    prestige: league.prestige,
    entity: league,
    href: entityPath('league', league.id),
    status: 'season',
    phase: 'league',
    meta: leader
      ? `${leader.abbreviation || leader.name} ${formatRecord(leader.wins, leader.losses)}`
      : 'No table yet',
    leader,
    rowCount: rows.length,
  }
}

/**
 * Build a tournament hub card (any status — catalog includes everything).
 */
function tournamentHubCard(tournament) {
  return {
    kind: 'tournament',
    id: tournament.id,
    name: tournament.name,
    prestige: tournament.prestige,
    entity: tournament,
    href: entityPath('tournament', tournament.id),
    status: tournament.status,
    phase: tournament.phase,
    meta: [statusLabel(tournament.status), tournament.total_entrants != null ? `${tournament.total_entrants} teams` : null]
      .filter(Boolean)
      .join(' · '),
    tournament,
  }
}

/**
 * Seed map for BracketView from stage entries (club playoffs use entry.seed).
 */
function stageSeedByTeamId(stage, teamSource = 'club') {
  const preferEntrySeed = teamSource === 'club'
  return Object.fromEntries(
    (stage?.entries || [])
      .filter((entry) => {
        if (entry.team?.id == null) return false
        const value = preferEntrySeed
          ? (entry.seed ?? entry.seed_label ?? entry.elo_rank)
          : (entry.elo_rank ?? entry.seed_label ?? entry.seed)
        return value != null
      })
      .map((entry) => [
        entry.team.id,
        preferEntrySeed
          ? (entry.seed ?? entry.seed_label ?? entry.elo_rank)
          : (entry.elo_rank ?? entry.seed_label ?? entry.seed),
      ]),
  )
}

/**
 * Home tournament panel — current (active) stage standings or bracket.
 * Slim overview picks the live stage; stage endpoint supplies full games.
 */
function HomeTournamentStage({ tournamentId, fallbackCard }) {
  const detail = useJson(tournamentId ? `/api/tournaments/${tournamentId}` : null, {
    enabled: Boolean(tournamentId),
    deps: [tournamentId],
  })
  const overviewStage = pickActiveStage(detail.data)
  const stageNumber = overviewStage?.stage_number
  const stageDetail = useJson(
    tournamentId && stageNumber != null ? `/api/tournaments/${tournamentId}/stages/${stageNumber}` : null,
    {
      enabled: Boolean(tournamentId && stageNumber != null),
      deps: [tournamentId, stageNumber],
    },
  )
  // Never render game trees from slim overview (games_included=false) — wait for stage detail.
  const stageMeta = stageDetail.data || overviewStage
  const stage = stageDetail.data
  const showPools = isHomePoolStage(stage)
  const showBracket = isHomeBracketStage(stage)
  const isRace = stage?.format === 'swiss_pool_race'
  const raceThresholds = readRaceThresholds(stage?.config)
  const preferEntrySeed = (detail.data?.team_source || 'club') === 'club'
  const stageLabel = stageMeta
    ? `Stage ${stageMeta.stage_number}: ${stageMeta.name}`
    : 'Tournament stage loads with the bracket.'
  const waitingOnStage =
    Boolean(tournamentId && stageNumber != null) && stageDetail.loading && !stageDetail.data
  const loadingStage = (detail.loading && !detail.data) || waitingOnStage
  const seriesCount = homeBracketSeriesCount(stage || stageMeta)
  const largeBracket = seriesCount > HOME_LARGE_BRACKET_SERIES
  const roundFilter = homeBracketRoundFilter(stage || stageMeta)
  const stageNumbers = (detail.data?.stages || []).map((row) => Number(row.stage_number) || 0)
  const maxStageNumber = stageNumbers.length ? Math.max(...stageNumbers) : Number(stage?.stage_number) || 0

  return (
    <Panel
      title={fallbackCard.name}
      subtitle={stageMeta ? stageLabel : 'Select a cup — stage details load here.'}
      className="w-full"
      collapsible={false}
      action={
        <Link to={fallbackCard.href} className="text-xs font-semibold uppercase tracking-[0.18em] text-link hover:text-link-hover">
          Full bracket →
        </Link>
      }
    >
      <div className="flex flex-wrap gap-2">
        <PillBadge label="Status" value={fallbackCard.status} />
        {stageMeta?.status ? <PillBadge label="Stage" value={stageMeta.status} /> : null}
        {fallbackCard.tournament?.league_name ? (
          <PillBadge label="Host" value={fallbackCard.tournament.league_name} />
        ) : null}
        {stageMeta ? <PillBadge label="Format" value={stageMeta.format} /> : null}
        {stageMeta?.current_bracket_round ? (
          <PillBadge label="Round" value={String(stageMeta.current_bracket_round)} />
        ) : null}
      </div>
      {loadingStage ? (
        <div className="mt-4">
          <LoadingState label="Loading live stage..." />
        </div>
      ) : null}
      {detail.error || stageDetail.error ? (
        <div className="mt-4">
          <ErrorState
            error={detail.error || stageDetail.error}
            onRetry={() => {
              detail.reload()
              stageDetail.reload()
            }}
          />
        </div>
      ) : null}
      {showBracket ? (
        <div className="mt-4 overflow-x-auto">
          {largeBracket ? (
            <p className="mb-3 text-sm text-ink-muted">
              Large field — showing the current round on Home. Open the full bracket for the complete tree.
            </p>
          ) : null}
          <BracketView
            games={stage.bracket_games}
            preferChartView={!largeBracket}
            initialRoundFilter={roundFilter}
            seedByTeamId={stageSeedByTeamId(stage, detail.data?.team_source)}
            lossesByTeamId={lossesByTeamIdFromEntries(stage?.entries)}
            higherSeedOnTop={detail.data?.team_source === 'club'}
          />
        </div>
      ) : null}
      {showPools ? (
        <div className="mt-4">
          {isRace ? (
            <RaceStandings
              groups={stage.groups}
              winsToAdvance={raceThresholds.winsToAdvance}
              lossesToEliminate={raceThresholds.lossesToEliminate}
              preferEntrySeed={preferEntrySeed}
            />
          ) : (
            <PoolStandings
              groups={stage.groups}
              tiebreakers={stage.config?.tiebreakers}
              advancementRules={stage.advancement_rules}
              isLastStage={Number(stage.stage_number) === maxStageNumber}
              twoColumn={false}
            />
          )}
        </div>
      ) : null}
      {!loadingStage && !detail.error && !stageDetail.error && !showBracket && !showPools ? (
        <p className="mt-4 text-sm text-ink-muted">
          {fallbackCard.meta}. Standings or bracket for this stage appear once games are scheduled.
        </p>
      ) : null}
    </Panel>
  )
}

/**
 * Compact competition card — equal visual weight for leagues and tournaments.
 */
function CompetitionCard({ card, selected, onSelect }) {
  const isPrimary = selected
  return (
    <button
      type="button"
      onClick={() => onSelect(card)}
      className={`w-full border px-3 py-3 text-left transition ${
        isPrimary ? 'border-ink bg-paper-raised' : 'border-rule bg-paper hover:border-ink/40'
      }`}
      style={isPrimary ? getBrandGradientStyle(card.entity) : undefined}
    >
      <div className="flex items-start gap-3">
        <LogoBadge entity={card.entity} size={isPrimary ? 'sm' : 'xs'} shape="rounded-lg" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <p className={`font-display font-bold text-ink ${isPrimary ? 'text-lg' : 'text-base'}`}>{card.name}</p>
            <PillBadge value={card.kind === 'league' ? 'League' : 'Tournament'} tone="accent" />
            {card.kind === 'tournament' ? <PillBadge value={card.status} /> : null}
          </div>
          <p className="mt-1 text-sm text-ink-muted">{card.meta}</p>
        </div>
      </div>
    </button>
  )
}

/**
 * Commissioner home — competition hub with mixed world scores and news.
 */
function Home() {
  const seasonState = useJson('/api/season/state')
  const [groupMode, setGroupMode] = useState('league')
  const [hubChoice, setHubChoice] = useState(() => loadHomeHubChoice())
  const [hubFilter, setHubFilter] = useState('')
  const leagues = useJson('/api/leagues')
  const standings = useJson('/api/standings')
  const tournaments = useJson('/api/tournaments')
  const latest = useJson('/api/results/latest')
  const news = useJson('/api/news?limit=8')

  const isLoading =
    leagues.loading || standings.loading || latest.loading || seasonState.loading || tournaments.loading
  const error = leagues.error || standings.error || latest.error || seasonState.error || tournaments.error

  const season = seasonState.data?.season
  const currentPhase = seasonState.data?.current_phase
  const hub = useMemo(
    () =>
      resolveHomeHub({
        phase: currentPhase,
        season,
        tournaments: tournaments.data || [],
        lastChoice: hubChoice,
      }),
    [currentPhase, season, tournaments.data, hubChoice],
  )

  const hubCards = useMemo(() => {
    const cards = []
    if (hub.showLeagues) {
      for (const league of leagues.data || []) {
        cards.push(leagueHubCard(league, standings.data || []))
      }
    }
    if (hub.showTournaments) {
      // Full season catalog (pending / live / complete) — same breadth as league cards.
      for (const tournament of hub.catalogCups) {
        cards.push(tournamentHubCard(tournament))
      }
    }
    return rankHubCards(cards, { currentPhase, lastChoice: hubChoice })
  }, [hub, leagues.data, standings.data, currentPhase, hubChoice])

  const selectedCard = useMemo(() => {
    if (hubChoice) {
      const match = hubCards.find((card) => card.kind === hubChoice.kind && card.id === hubChoice.id)
      if (match) {
        return match
      }
    }
    return pickPrimaryCard(hubCards, hubChoice)
  }, [hubCards, hubChoice])

  const filteredHubCards = useMemo(() => filterHubCards(hubCards, hubFilter), [hubCards, hubFilter])

  function handleSelectCard(card) {
    const choice = { kind: card.kind, id: card.id }
    setHubChoice(choice)
    saveHomeHubChoice(choice)
  }

  if (isLoading && !standings.data && !latest.data && !leagues.data) {
    return <LoadingState label="Loading commissioner dashboard..." />
  }

  if (error) {
    return (
      <ErrorState
        error={error}
        onRetry={() => [leagues, standings, latest, seasonState, tournaments].forEach((item) => item.reload())}
      />
    )
  }

  const selectedLeagueId = selectedCard?.kind === 'league' ? selectedCard.id : ''
  const snapshotGroupMode = normalizeStandingsGroup(groupMode)
  const snapshotRows = selectedLeagueId
    ? (standings.data || []).filter((row) => row.league_id === selectedLeagueId)
    : []
  const snapshotColumns = [
    ...STANDINGS_STAT_COLUMNS,
    ...(snapshotGroupMode === 'league' && !selectedLeagueId
      ? [
          {
            key: 'league',
            header: 'League',
            render: (row) =>
              row.league_id ? (
                <Link
                  to={`/leagues/${row.league_id}`}
                  className="text-link transition hover:text-link-hover"
                  title={row.league_name}
                >
                  <AbbrCell value={row.league_abbreviation || row.league_name} />
                </Link>
              ) : (
                'Independent'
              ),
          },
        ]
      : []),
  ]
  const latestSummary = summarizeSimPayload(latest.data?.payload, latest.data?.result_type)
  const latestHighlights = extractHighlightsFromPayload(latest.data?.payload)
  const latestHeadline = primarySimHeadline(latest.data?.payload) || latest.data?.headline
  // SIM-508: digest is derived from the newest completed job; a newer job
  // replaces it on the next fetch rather than accumulating entries.
  const latestDigest = extractLatestDigest(latest.data)
  const digestForActiveSave = digestBelongsToSave(latest.data?.digest, getJsonCacheSaveId())
  const digestEntries = digestForActiveSave ? latestDigest.entries : []
  const digestGames = digestEntries.filter((entry) => entry.gameId != null)
  const payloadGames = latestSummary.games.length
    ? latestSummary.games
    : extractGamesFromPayload(latest.data?.payload)
  const latestGames = payloadGames.length
    ? payloadGames.map((row) => ({
        ...row,
        game_id: row.game_id ?? row.gameId ?? row.id ?? null,
        headline: row.headline || row.title || '',
      }))
    : digestGames
  const firstGameId =
    latestGames?.[0]?.game_id || latestGames?.[0]?.id || latestGames?.[0]?.gameId
  const seasonLabel = seasonState.data ? `Season ${seasonState.data.season}` : 'World Dashboard'
  const eventName = activeEventName({
    name: seasonState.data?.active_event_name,
    season: seasonState.data?.season,
    phase: seasonState.data?.current_phase,
    tournaments: tournaments.data || [],
  })
  const dateline = seasonState.data ? formatSeasonHeader(seasonState.data, eventName) : '—'
  const liveLabel =
    hub.liveTrack === 'leagues' ? 'League season' : hub.liveTrack === 'tournaments' ? 'Tournament track' : 'Idle — last desk'
  const remainingCards = filteredHubCards.filter(
    (card) => !(selectedCard && card.kind === selectedCard.kind && card.id === selectedCard.id),
  )
  const tournamentFocus = selectedCard?.kind === 'tournament'
  const leagueFocus = selectedCard?.kind === 'league'
  const hubFilterPlaceholder = hub.showTournaments ? 'Filter tournaments...' : 'Filter leagues...'
  const hubSubtitle = hub.showTournaments
    ? `${liveLabel}. Every cup this season is selectable — filter to find Olympics, playoffs, and clubs.`
    : `${liveLabel}. Select a league card. Idle restores your last choice.`

  const latestStepSection = (
    <section className="border-b border-rule pb-6">
      <p className="text-[11px] font-semibold uppercase tracking-[0.28em] text-accent">
        {latest.data?.result_type ? statusLabel(latest.data.result_type) : 'Latest step'}
      </p>
      {latestHighlights.length ? (
        <ul className="mt-3 space-y-2">
          {latestHighlights.slice(0, 1).map((item) => (
            <li key={item.headline} className="font-display text-2xl font-bold leading-snug text-ink md:text-3xl">
              {item.headline}
              {item.tournament_id ? (
                <>
                  {' '}
                  <Link to={`/tournaments/${item.tournament_id}`} className="font-sans text-base font-semibold text-link hover:text-link-hover">
                    Bracket →
                  </Link>
                </>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-3 font-display text-2xl font-bold leading-snug text-ink md:text-3xl">
          {latestHeadline || 'Awaiting the next sim'}
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-ink-muted">
        <span>
          {latestSummary.gamesCount
            ? `${latestSummary.gamesCount} games last step`
            : 'No recent event'}
        </span>
        {latest.data ? <span>{formatSimWhen({ ...latest.data, ...(latest.data.payload || {}) })}</span> : null}
        {latestDigest.job?.id ? <span>Job #{latestDigest.job.id}</span> : null}
        <Link to="/results/latest" className="font-semibold text-link hover:text-link-hover">
          Full results
        </Link>
        {firstGameId ? (
          <Link to={`/games/${firstGameId}`} className="font-semibold text-link hover:text-link-hover">
            Box score
          </Link>
        ) : null}
      </div>

      {/* SIM-508: reload-safe digest for the latest completed job. */}
      <div className="mt-5 border-t border-rule pt-4">
        <p className="text-[11px] font-semibold uppercase tracking-[0.22em] text-ink-faint">
          Latest activity digest
        </p>
        {latest.loading ? (
          <div className="mt-3">
            <LoadingState label="Loading latest activity..." />
          </div>
        ) : null}
        {!latest.loading && latest.error ? (
          <div className="mt-3">
            <ErrorState error={latest.error} onRetry={latest.reload} />
          </div>
        ) : null}
        {!latest.loading && !latest.error && !latest.data ? (
          <div className="mt-3">
            <EmptyState
              title="No completed simulation yet"
              description="Advance the calendar from the header; the latest completed job digest will appear here."
            />
          </div>
        ) : null}
        {!latest.loading && !latest.error && latest.data && !digestForActiveSave ? (
          <p className="mt-3 text-sm text-ink-muted">
            The previous save’s activity is hidden. Reload after this save’s next simulation.
          </p>
        ) : null}
        {!latest.loading && !latest.error && latest.data && digestForActiveSave && !digestEntries.length ? (
          <p className="mt-3 text-sm text-ink-muted">
            No notable highlights in the latest completed job.
          </p>
        ) : null}
        {digestEntries.length ? (
          <ul className="mt-3 divide-y divide-rule border border-rule">
            {digestEntries.map((entry, index) => (
              <li key={`${entry.kind}-${entry.href || entry.headline}-${index}`} className="px-3 py-2.5">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  {entry.href ? (
                    <Link to={entry.href} className="font-medium text-link hover:text-link-hover">
                      {entry.headline}
                    </Link>
                  ) : (
                    <span className="font-medium text-ink">{entry.headline}</span>
                  )}
                  {entry.season != null ? (
                    <span className="text-xs text-ink-faint">Season {entry.season}</span>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </section>
  )

  const hubSection = (
    <section>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3 border-b border-rule pb-3">
        <div>
          <h2 className="font-display text-xl font-bold text-ink">Competition hub</h2>
          <p className="mt-1 text-sm text-ink-muted">{hubSubtitle}</p>
        </div>
        <div className="flex flex-wrap gap-3 text-xs font-semibold uppercase tracking-[0.18em]">
          <Link to="/standings" className="text-link hover:text-link-hover">
            Standings →
          </Link>
          <Link to="/tournaments" className="text-link hover:text-link-hover">
            Tournaments →
          </Link>
        </div>
      </div>

      {hubCards.length ? (
        <div className="space-y-3">
          <label className="block">
            <span className="sr-only">{hubFilterPlaceholder}</span>
            <input
              type="search"
              value={hubFilter}
              onChange={(event) => setHubFilter(event.target.value)}
              placeholder={hubFilterPlaceholder}
              className="w-full border border-rule bg-paper px-3 py-2 text-sm text-ink placeholder:text-ink-faint focus:border-ink focus:outline-none"
            />
          </label>
          {selectedCard ? <CompetitionCard card={selectedCard} selected onSelect={handleSelectCard} /> : null}
          {remainingCards.length ? (
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
              {remainingCards.map((card) => (
                <CompetitionCard key={`${card.kind}-${card.id}`} card={card} selected={false} onSelect={handleSelectCard} />
              ))}
            </div>
          ) : hubFilter.trim() ? (
            <p className="text-sm text-ink-muted">No competitions match “{hubFilter.trim()}”.</p>
          ) : null}
        </div>
      ) : (
        <EmptyState
          title="No competitions on this desk"
          description="League cards appear during the league phase. Tournament cards list every cup for the live season. Advance the calendar, or open Standings / Tournaments from the sidebar."
        />
      )}
    </section>
  )

  const leagueTablePanel = leagueFocus ? (
    <Panel
      title={`${selectedCard.name} table`}
      subtitle="Spreadsheet-usable standings for the selected league."
      className="w-full"
      collapsible={false}
      action={
        <Link to={`/leagues/${selectedCard.id}`} className="text-xs font-semibold uppercase tracking-[0.18em] text-link hover:text-link-hover">
          League page →
        </Link>
      }
    >
      <div className="mb-4">
        <StandingsGroupToggle value={groupMode} onChange={setGroupMode} modes={STANDINGS_GROUP_MODES} />
      </div>
      <StandingsGroupView
        rows={snapshotRows}
        groupMode={groupMode}
        scopedToLeague
        wrapInPanels={false}
        emptyText="No standings rows available."
        sortable
        filterable
        filterPlaceholder="Filter clubs..."
        defaultSort={{ key: 'win_pct', direction: 'desc' }}
        columns={snapshotColumns}
      />
    </Panel>
  ) : null

  const tournamentStagePanel = tournamentFocus ? (
    <HomeTournamentStage tournamentId={selectedCard.id} fallbackCard={selectedCard} />
  ) : null

  return (
    <div className="space-y-8">
      <header className="border-y-2 border-ink py-5">
        <div className="flex flex-wrap items-baseline justify-between gap-3 border-b border-rule pb-3">
          <p className="text-[11px] font-semibold uppercase tracking-[0.32em] text-ink-faint">
            Commissioner desk
          </p>
          <div className="flex flex-wrap items-center gap-4">
            <Link
              to="/history"
              className="text-[11px] font-semibold uppercase tracking-[0.2em] text-link hover:text-link-hover"
            >
              History archive
            </Link>
            {seasonState.data?.season ? (
              <>
                <Link
                  to={`/yearly-report/${Number(seasonState.data.season) - 1}`}
                  className="text-[11px] font-semibold uppercase tracking-[0.2em] text-link hover:text-link-hover"
                >
                  Yearly report
                </Link>
                <Link
                  to={`/review/${Number(seasonState.data.season) - 1}`}
                  className="text-[11px] font-semibold uppercase tracking-[0.2em] text-link hover:text-link-hover"
                >
                  Year in review
                </Link>
              </>
            ) : null}
          </div>
        </div>
        <div className="mt-4 flex flex-col gap-2 md:flex-row md:items-end md:justify-between">
          <div>
            <h1 className="font-display text-4xl font-bold tracking-tight text-ink md:text-5xl">
              {seasonLabel}
            </h1>
            <p className="mt-2 text-sm text-ink-muted">{dateline}</p>
          </div>
          <p className="max-w-md text-sm leading-6 text-ink-muted md:text-right">
            Leagues and tournaments share this desk. Sim, review, and open whichever competition needs attention.
          </p>
        </div>
      </header>

      {/* SIM-380: live stage is primary when a cup is focused; scores/news stay below. */}
      {tournamentFocus ? tournamentStagePanel : null}
      {tournamentFocus ? null : latestStepSection}
      {tournamentFocus ? null : hubSection}
      {leagueFocus ? leagueTablePanel : null}
      {tournamentFocus ? hubSection : null}
      {tournamentFocus ? latestStepSection : null}

      <div className="grid items-start gap-8 border-t border-rule pt-6 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        <section>
          <div className="mb-4 flex items-end justify-between border-b border-rule pb-3">
            <div>
              <h2 className="font-display text-xl font-bold text-ink">Latest games</h2>
              <p className="mt-1 text-sm text-ink-muted">World-mixed scores from the most recent sim step.</p>
            </div>
          </div>
          {latest.data ? (
            <div className="space-y-0 divide-y divide-rule border border-rule">
              {latestGames.slice(0, 5).map((row) => (
                <div
                  key={row.game_id || row.id}
                  className="px-3 py-2.5"
                  style={
                    row.away_team && row.home_team
                      ? getMatchupCardStyle(row.away_team, row.home_team)
                      : undefined
                  }
                >
                  {row.away_team && row.home_team ? (
                    <MatchupMark awayTeam={row.away_team} homeTeam={row.home_team} gameId={row.game_id} score={`${row.away_score} - ${row.home_score}`} />
                  ) : (
                    <Link to={`/games/${row.game_id}`} className="text-link">
                      Game {row.game_id}
                    </Link>
                  )}
                </div>
              ))}
              {!latestGames.length ? (
                <EmptyState title="No games in last step" description="Run sim from the header." />
              ) : null}
            </div>
          ) : (
            <EmptyState title="No results yet" description="Run sim from the header." />
          )}
        </section>

        <section>
          <div className="mb-4 flex items-end justify-between border-b border-rule pb-3">
            <div>
              <h2 className="font-display text-xl font-bold text-ink">News briefs</h2>
              <p className="mt-1 text-sm text-ink-muted">Bracket winners, awards, and running storylines.</p>
            </div>
            <Link to="/news" className="text-xs font-semibold uppercase tracking-[0.18em] text-link hover:text-link-hover">
              All news →
            </Link>
          </div>
          <DataTable
            rows={news.data || []}
            emptyText="No headlines yet."
            getRowKey={(row) => row.id}
            columns={[
              {
                key: 'headline',
                header: 'Story',
                render: (row) => (
                  <div>
                    <p className="font-medium text-ink">{row.headline}</p>
                    {row.detail ? <p className="mt-1 text-xs text-ink-muted line-clamp-2">{row.detail}</p> : null}
                    <p className="text-xs text-ink-faint">{formatSimWhen(row)}</p>
                  </div>
                ),
              },
              {
                key: 'team',
                header: 'Team',
                render: (row) => (row.team ? <TeamMark team={row.team} size="xs" link /> : '—'),
              },
            ]}
          />
        </section>
      </div>
    </div>
  )
}

export default Home
