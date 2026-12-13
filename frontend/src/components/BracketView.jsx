/*
 * FILE GUIDE — BracketView.jsx
 * What this is: Visual elimination bracket with series results.
 * What the user sees: Winners/losers bracket trees; grand finals as a flat horizontal series row with (losses);
 *   seeding type (avoid_pool / same_pool / pool_partners, or the true-rank source) on the bracket toolbar.
 * API endpoints: None; uses tournament bracket games
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import SeriesView from './SeriesView.jsx'
import EntityLink from './EntityLink.jsx'
import TeamMark, { TeamNameText } from './TeamMark.jsx'
import { useCollapsibleExpanded } from '../lib/collapsePrefs.js'
import { formatSeedBadge } from '../lib/seedDisplay.js'
import {
  initialShowBracketSeeds,
  writeShowBracketSeeds,
} from '../lib/bracketPrefs.js'
import { CollapseToggle } from './CollapsibleSection.jsx'
import { EmptyState } from './AppSection.jsx'
import { HelpTip } from './AuthoringKit.jsx'
import AbbreviationTips from './AbbreviationTips.jsx'
import { BRACKET_TIPS } from '../lib/gameplayFieldTips.js'
import { formatSeriesLengthChip, getBrandColors, groupBy } from '../lib/format.js'
import {
  BRACKET_TREE_LABELS,
  bracketConnectorPaths,
  bracketTeamRowStyle,
  bracketTreeTitle,
  buildBracketSeries,
  buildSeriesScoreColumns,
  chartLayoutForBestOf,
  collapsedL2OpeningLabel,
  groupBracketSeriesByIndependentBracket,
  groupBracketSeriesByTree,
  layoutBracketPreferred,
  matchupGridClassName,
  parseBracketSlot,
  roundLabel,
} from '../lib/bracketLayout.js'

// Round label row (min-h-7 + mb-3) above the absolutely positioned match area.
const ROUND_HEADER_OFFSET = 40

const TREE_ORDER = ['W', 'L', 'L1', 'L2', 'GF']

/**
 * Bracket Round Group Key.
 */
function bracketRoundGroupKey(game) {
  if (game?.bracket_slot) {
    const { tree, round } = parseBracketSlot(game.bracket_slot)
    return `${tree}|${round}`
  }
  if (game?.bracket_tree && game?.bracket_round != null) {
    return `${game.bracket_tree}|${game.bracket_round}`
  }
  return `wave|${game?.round_number || 1}`
}

/**
 * Bracket Round Group Label.
 */
function bracketRoundGroupLabel(key, maxRoundByTree = {}, apiLabelByKey = {}) {
  if (key.startsWith('wave|')) {
    return `Wave ${key.replace('wave|', '')}`
  }
  const [tree, roundText] = key.split('|')
  const round = Number(roundText)
  const maxRound = maxRoundByTree[tree] ?? (Number.isFinite(round) ? round : 1)
  return roundLabel(round, { tree, maxRound, apiLabel: apiLabelByKey[key] || null })
}

/**
 * Count Series.
 */
function countSeries(games = []) {
  return Object.keys(groupBy(games, (game) => game.bracket_slot || 'Series')).length
}

/**
 * Unique configured best-of lengths from series or raw bracket games.
 */
function uniqueBestOfLengths(items = []) {
  return [...new Set(
    items
      .map((item) => Number(item.bestOf ?? item.best_of))
      .filter((value) => Number.isFinite(value) && value > 0),
  )].sort((left, right) => left - right)
}

/**
 * Configured series length label for a round (full wording).
 * SIM-466: first-to-X wins, not raw best-of game count.
 */
function roundBestOfLabel(items = []) {
  const lengths = uniqueBestOfLengths(items)
  if (!lengths.length) {
    return null
  }
  return lengths.map((length) => formatSeriesLengthChip(length)).filter(Boolean).join(' / ')
}

/**
 * Compact series-length label for matchup cards (e.g. FT3 for best-of-5).
 */
function compactBestOfLabel(bestOf) {
  return formatSeriesLengthChip(bestOf, { compact: true })
}

/**
 * React component: Best Of Badge.
 */
function BestOfBadge({ items, compact = false }) {
  if (compact && items?.length === 1) {
    const label = compactBestOfLabel(items[0]?.bestOf ?? items[0]?.best_of)
    return label ? (
      <span className="inline-flex rounded bg-accent px-1.5 py-0.5 text-[10px] font-black uppercase tracking-[0.12em] text-paper">
        {label}
      </span>
    ) : null
  }
  const label = roundBestOfLabel(items)
  return label ? (
    <span className="inline-flex rounded-md bg-accent px-2.5 py-1 text-xs font-black uppercase tracking-[0.16em] text-paper">
      {label}
    </span>
  ) : null
}

/**
 * Single tennis/box-score cell; links to the game when played.
 */
function ScoreCell({ value, gameId, won = false, pending = false }) {
  const content = (
    <span
      className={`flex h-full min-w-[1.65rem] items-center justify-center px-1 text-sm tabular-nums ${
        won ? 'font-bold' : pending || value == null ? 'opacity-45' : 'opacity-90'
      }`}
    >
      {value == null ? '—' : value}
    </span>
  )
  if (gameId) {
    return (
      <Link
        to={`/games/${gameId}`}
        className="flex h-full items-stretch hover:bg-black/10"
        onClick={(event) => event.stopPropagation()}
        title="Game detail"
      >
        {content}
      </Link>
    )
  }
  return content
}

/**
 * React component: Bracket Team Row (logo/name + per-game scores + series total).
 */
function BracketTeamRow({
  team,
  scoreColumns = [],
  scoreKey = 'topScore',
  wonKey = 'topWon',
  seriesWins = null,
  isWinner,
  isLoser,
  seed,
  showSeeds = true,
  linkTeam = false,
  lossCount = null,
  compact = false,
}) {
  const colors = team ? getBrandColors(team) : null
  const rowStyle = bracketTeamRowStyle(team)
  // Name/score inherit standings-bar text color from rowStyle.color (no text-ink).
  // whitespace-nowrap + truncate: safety net for the ≤20-char ladder; chartLayoutForBestOf
  // sizes nameStrip for bold ~20ch at compact 13px so ellipsis should not engage (SIM-431).
  const nameClass = `min-w-0 flex-1 truncate whitespace-nowrap leading-snug ${compact ? 'text-[13px]' : 'text-[15px]'} ${
    isWinner ? 'font-semibold' : ''
  }`
  const nameLabel = team ? <TeamNameText team={team} lossCount={lossCount} /> : 'TBD'

  return (
    <div
      className={`flex items-stretch ${isLoser ? 'opacity-45' : ''}`}
      style={rowStyle}
    >
      <div className={`flex min-w-0 flex-1 items-center gap-2 ${compact ? 'py-1.5 pl-2 pr-1.5' : 'py-2 pl-2.5 pr-2'}`}>
        {/* Match LogoBadge `header` (h-8); compact used to clip logos in an h-7 box (SIM-420). */}
        <div className="h-8 w-8 shrink-0 overflow-hidden rounded-md">
          {team ? (
            <TeamMark team={team} size="header" logoOnly link={linkTeam} />
          ) : (
            <div className="h-full w-full rounded-md bg-paper-deep" title="TBD" />
          )}
        </div>
        {showSeeds && seed != null ? (
          <span
            className="shrink-0 rounded-md px-1.5 py-0.5 text-[10px] font-bold tabular-nums text-paper"
            style={
              colors
                ? { backgroundColor: colors.secondary, color: colors.primary || '#1c1917', boxShadow: `0 0 0 1px ${colors.secondary}` }
                : { backgroundColor: 'var(--paper-deep)', color: 'var(--ink)' }
            }
          >
            {formatSeedBadge(seed)}
          </span>
        ) : null}
        {team && linkTeam ? (
          <EntityLink
            type="team"
            id={team.id}
            isNational={Boolean(team.is_national)}
            className={nameClass}
          >
            {nameLabel}
          </EntityLink>
        ) : (
          <p className={nameClass}>{nameLabel}</p>
        )}
      </div>
      <div className="flex shrink-0 items-stretch border-l border-rule/70">
        {scoreColumns.map((column) => (
          <div
            key={column.gameNumber}
            className="flex items-stretch border-r border-rule/50 last:border-r-0"
          >
            <ScoreCell
              value={column[scoreKey]}
              gameId={column.gameId}
              won={Boolean(column.played && column[wonKey])}
              pending={!column.played}
            />
          </div>
        ))}
        <div className="flex min-w-[1.85rem] items-center justify-center border-l border-rule bg-black/5 px-1.5">
          <span className={`text-base font-semibold tabular-nums ${isWinner ? '' : 'opacity-80'}`}>
            {seriesWins ?? '—'}
          </span>
        </div>
      </div>
    </div>
  )
}

/**
 * Order matchup rows for display. Club playoffs show the better seed on top even
 * though the engine assigns higher seed as home (bottom row in away/home layout).
 */
function matchupDisplayTeams(awayTeam, homeTeam, wins, decided, seedByTeamId, higherSeedOnTop) {
  const awayWins = wins[awayTeam?.id] || 0
  const homeWins = wins[homeTeam?.id] || 0
  if (!higherSeedOnTop) {
    return {
      topTeam: awayTeam,
      bottomTeam: homeTeam,
      topWins: awayWins,
      bottomWins: homeWins,
      topWinner: decided && awayWins > homeWins,
      bottomWinner: decided && homeWins > awayWins,
    }
  }

  const awaySeed = Number(seedByTeamId[awayTeam?.id])
  const homeSeed = Number(seedByTeamId[homeTeam?.id])
  const awayIsTop =
    Number.isFinite(awaySeed) && Number.isFinite(homeSeed)
      ? awaySeed <= homeSeed
      : !Number.isFinite(homeSeed) || (Number.isFinite(awaySeed) && awaySeed <= homeSeed)

  if (awayIsTop) {
    return {
      topTeam: awayTeam,
      bottomTeam: homeTeam,
      topWins: awayWins,
      bottomWins: homeWins,
      topWinner: decided && awayWins > homeWins,
      bottomWinner: decided && homeWins > awayWins,
    }
  }

  return {
    topTeam: homeTeam,
    bottomTeam: awayTeam,
    topWins: homeWins,
    bottomWins: awayWins,
    topWinner: decided && homeWins > awayWins,
    bottomWinner: decided && awayWins > homeWins,
  }
}

/**
 * React component: Bracket Matchup Card.
 */
function BracketMatchupCard({
  node,
  className = '',
  style,
  compact = false,
  seedByTeamId = {},
  seedLabelByTeamId = {},
  showSeeds = true,
  higherSeedOnTop = false,
  lossesByTeamId = {},
  showLossCounts = false,
  preferPairLosses = false,
}) {
  const { awayTeam, homeTeam, wins, decided, slot, firstGameId, bestOf, seriesStatus, pairLosses, games } =
    node
  const {
    topTeam,
    bottomTeam,
    topWins,
    bottomWins,
    topWinner,
    bottomWinner,
  } = matchupDisplayTeams(awayTeam, homeTeam, wins, decided, seedByTeamId, higherSeedOnTop)
  // Show series win totals whenever games (or a handicap) have produced progress —
  // not only after the series is fully decided. Unplayed matchups stay as "—".
  const showSeriesScore = decided || topWins > 0 || bottomWins > 0
  const scoreColumns = buildSeriesScoreColumns(games || [], bestOf, {
    topTeamId: topTeam?.id,
    bottomTeamId: bottomTeam?.id,
  })
  const topColors = topTeam ? getBrandColors(topTeam) : null
  const bottomColors = bottomTeam ? getBrandColors(bottomTeam) : null
  const accent = topColors?.secondary || bottomColors?.secondary
  const seriesSizeLabel = compactBestOfLabel(bestOf)
  const statusLabel =
    seriesStatus === 'scheduled'
      ? 'Scheduled'
      : seriesStatus === 'in_progress'
        ? 'In progress'
        : seriesStatus === 'preview'
          ? 'Upcoming'
          : null
  // GF: prefer per-series pair_losses (frozen at pairing). Do not show a live
  // running loss badge that updates mid-GF — losses matter per game (SIM-351).
  const lossSource = preferPairLosses && pairLosses ? pairLosses : showLossCounts ? lossesByTeamId : null
  const topLossCount = lossSource && topTeam?.id != null ? lossSource[topTeam.id] : null
  const bottomLossCount = lossSource && bottomTeam?.id != null ? lossSource[bottomTeam.id] : null
  const resolvedTopLoss =
    topLossCount != null && Number.isFinite(Number(topLossCount)) ? Number(topLossCount) : null
  const resolvedBottomLoss =
    bottomLossCount != null && Number.isFinite(Number(bottomLossCount)) ? Number(bottomLossCount) : null
  const showGameHeaders = !compact && scoreColumns.length > 1

  return (
    <div
      className={`overflow-hidden border border-rule bg-paper-raised shadow-sm transition hover:brightness-[1.03] ${className}`}
      style={{
        ...style,
        ...(accent ? { boxShadow: `inset 0 0 0 2px ${accent}55`, borderColor: `${accent}66` } : {}),
      }}
    >
      <div className="flex items-center justify-between gap-2 border-b border-rule px-2.5 py-1">
        <p className="truncate text-[10px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
          {compact ? (seriesSizeLabel ? 'Series' : slot) : slot}
        </p>
        <div className="flex shrink-0 items-center gap-1.5">
          {statusLabel ? (
            <span
              className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-[0.12em] ${
                seriesStatus === 'in_progress'
                  ? 'bg-warning text-paper'
                  : seriesStatus === 'scheduled'
                    ? 'bg-link text-paper'
                    : 'bg-paper-deep text-ink'
              }`}
            >
              {statusLabel}
            </span>
          ) : null}
          {seriesSizeLabel ? (
            <span className="rounded bg-accent px-1.5 py-0.5 text-[10px] font-black uppercase tracking-[0.12em] text-paper">
              {seriesSizeLabel}
            </span>
          ) : null}
        </div>
      </div>
      {showGameHeaders ? (
        <div className="flex items-stretch border-b border-rule/60 bg-paper-deep/40 text-[9px] font-bold uppercase tracking-[0.14em] text-ink-faint">
          <div className="min-w-0 flex-1" />
          <div className="flex shrink-0 items-stretch border-l border-rule/70">
            {scoreColumns.map((column) => (
              <div
                key={`h-${column.gameNumber}`}
                className="flex min-w-[1.65rem] items-center justify-center border-r border-rule/50 px-1 last:border-r-0"
              >
                G{column.gameNumber}
              </div>
            ))}
            <div className="flex min-w-[1.85rem] items-center justify-center border-l border-rule px-1.5">
              Σ
            </div>
          </div>
        </div>
      ) : null}
      <div>
        <BracketTeamRow
          team={topTeam}
          seed={seedLabelByTeamId[topTeam?.id] ?? seedByTeamId[topTeam?.id]}
          showSeeds={showSeeds}
          scoreColumns={scoreColumns}
          scoreKey="topScore"
          wonKey="topWon"
          seriesWins={showSeriesScore ? topWins : null}
          isWinner={topWinner}
          isLoser={decided && bottomWinner}
          linkTeam={!firstGameId}
          lossCount={resolvedTopLoss}
          compact={compact}
        />
        <div className="h-px bg-rule" />
        <BracketTeamRow
          team={bottomTeam}
          seed={seedLabelByTeamId[bottomTeam?.id] ?? seedByTeamId[bottomTeam?.id]}
          showSeeds={showSeeds}
          scoreColumns={scoreColumns}
          scoreKey="bottomScore"
          wonKey="bottomWon"
          seriesWins={showSeriesScore ? bottomWins : null}
          isWinner={bottomWinner}
          isLoser={decided && topWinner}
          linkTeam={!firstGameId}
          lossCount={resolvedBottomLoss}
          compact={compact}
        />
      </div>
    </div>
  )
}

/**
 * React component: Bracket Round Filter.
 */
function BracketRoundFilter({ rounds, activeRound, onChange }) {
  if (rounds.length <= 1) {
    return null
  }

  return (
    <div className="flex flex-wrap gap-2">
      <button
        type="button"
        onClick={() => onChange('all')}
        className={`rounded-full px-3 py-1 text-xs font-semibold uppercase tracking-[0.16em] transition ${
          activeRound === 'all'
            ? 'bg-accent-soft text-link ring-1 ring-link/40'
            : 'bg-paper-raised text-ink-muted hover:text-ink'
        }`}
      >
        Full bracket
      </button>
      {rounds.map(({ round, label }) => (
        <button
          key={round}
          type="button"
          onClick={() => onChange(round)}
          className={`rounded-full px-3 py-1 text-xs font-semibold uppercase tracking-[0.16em] transition ${
            activeRound === round
              ? 'bg-accent-soft text-link ring-1 ring-link/40'
              : 'bg-paper-raised text-ink-muted hover:text-ink'
          }`}
        >
          {label}
        </button>
      ))}
    </div>
  )
}

/**
 * React component: Bracket Tree Filter.
 */
function BracketTreeFilter({ trees, activeTree, onChange }) {
  if (trees.length <= 1) {
    return null
  }

  return (
    <div className="flex flex-wrap gap-2">
      <button
        type="button"
        onClick={() => onChange('all')}
        className={`rounded-full px-3 py-1 text-xs font-semibold uppercase tracking-[0.16em] transition ${
          activeTree === 'all'
            ? 'bg-paper-deep text-ink ring-1 ring-rule-strong'
            : 'bg-paper-raised text-ink-muted hover:text-ink'
        }`}
      >
        All brackets
      </button>
      {trees.map((tree) => (
        <button
          key={tree}
          type="button"
          onClick={() => onChange(tree)}
          className={`rounded-full px-3 py-1 text-xs font-semibold uppercase tracking-[0.16em] transition ${
            activeTree === tree
              ? 'bg-paper-deep text-ink ring-1 ring-rule-strong'
              : 'bg-paper-raised text-ink-muted hover:text-ink'
          }`}
        >
          {tree === 'W' ? 'Winners' : tree === 'GF' ? 'Grand Finals' : BRACKET_TREE_LABELS[tree] || tree}
        </button>
      ))}
    </div>
  )
}

/**
 * Flat grand-finals series row (no tree / connector layout) — games side-by-side.
 */
function GrandFinalsLane({
  title,
  series,
  roundFilter = 'all',
  seedByTeamId = {},
  seedLabelByTeamId = {},
  showSeeds = true,
  higherSeedOnTop = false,
}) {
  const maxRound = useMemo(() => Math.max(...series.map((entry) => entry.round), 1), [series])
  const labelFor = (round) => {
    const apiLabel = series.find((entry) => entry.round === round)?.roundLabel || null
    return roundLabel(round, { tree: 'GF', maxRound, apiLabel })
  }
  const chartLayout = useMemo(
    () => chartLayoutForBestOf(uniqueBestOfLengths(series)[0] ?? 1),
    [series],
  )

  const filteredRound = roundFilter === 'all' ? null : roundFilter
  const filteredTree = filteredRound?.split('|')?.[0]
  const filteredRoundNumber = filteredRound ? Number(filteredRound.split('|')[1]) : null

  if (!series.length) {
    return null
  }

  const ordered = [...series]
    .filter((entry) => {
      if (filteredRoundNumber == null) {
        return true
      }
      return entry.tree === filteredTree && entry.round === filteredRoundNumber
    })
    .sort((left, right) => left.round - right.round || left.matchIndex - right.matchIndex)

  if (!ordered.length) {
    return null
  }

  const heading =
    filteredRoundNumber != null ? labelFor(filteredRoundNumber) : title || BRACKET_TREE_LABELS.GF

  return (
    <div className="space-y-4 border border-rule bg-paper-deep/40 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-muted">{heading}</h4>
        <BestOfBadge items={ordered} />
      </div>
      <div className="overflow-x-auto pb-1">
        <div className="flex min-w-max flex-row items-start gap-3">
          {ordered.map((entry) => (
            <div
              key={entry.slot}
              className="shrink-0 space-y-1.5"
              style={{ width: chartLayout.columnWidth }}
            >
              {filteredRoundNumber == null && ordered.length > 1 ? (
                <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                  {labelFor(entry.round)}
                </p>
              ) : null}
              <BracketMatchupCard
                node={entry}
                seedByTeamId={seedByTeamId}
                seedLabelByTeamId={seedLabelByTeamId}
                showSeeds={showSeeds}
                higherSeedOnTop={higherSeedOnTop}
                preferPairLosses
              />
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

/**
 * React component: Bracket Chart Lane.
 */
function BracketChartLane({
  title,
  series,
  roundFilter = 'all',
  seedByTeamId = {},
  seedLabelByTeamId = {},
  showSeeds = true,
  higherSeedOnTop = false,
}) {
  const maxRound = useMemo(() => Math.max(...series.map((entry) => entry.round), 1), [series])
  const labelFor = (round) => {
    const apiLabel = series.find((entry) => entry.round === round)?.roundLabel || null
    return roundLabel(round, { tree: series[0]?.tree || 'W', maxRound, apiLabel })
  }
  const labelForColumn = (roundEntry) => {
    if (roundEntry?.collapsedRounds?.length) {
      const [first, second] = roundEntry.collapsedRounds
      return collapsedL2OpeningLabel({
        apiLabelR1: series.find((entry) => entry.round === first)?.roundLabel || null,
        apiLabelR2: series.find((entry) => entry.round === second)?.roundLabel || null,
      })
    }
    return labelFor(roundEntry.round)
  }
  const chartLayout = useMemo(
    () => chartLayoutForBestOf(uniqueBestOfLengths(series)[0] ?? 1),
    [series],
  )
  // Winners, losers, and middle all prefer tree layout; columns only on overlap fallback (SIM-352).
  // L2 R1+R2 collapse into one visual column when R3 exists (SIM-428 Option C).
  const layout = useMemo(() => layoutBracketPreferred(series, chartLayout), [series, chartLayout])
  const useColumnLayout = layout.layoutMode === 'columns'
  const connectorPaths = useMemo(
    () => (layout.layoutMode === 'tree' ? bracketConnectorPaths(layout) : []),
    [layout],
  )

  const filteredRound = roundFilter === 'all' ? null : roundFilter
  const filteredTree = filteredRound?.split('|')?.[0]
  const filteredRoundNumber = filteredRound ? Number(filteredRound.split('|')[1]) : null
  const visibleRounds =
    filteredRoundNumber == null
      ? layout.rounds
      : layout.rounds.filter((roundEntry) => {
          if (layout.tree !== filteredTree) {
            return false
          }
          if (roundEntry.collapsedRounds?.includes(filteredRoundNumber)) {
            // Single-round filter still shows the shared opening column, trimmed to that round.
            return true
          }
          return roundEntry.round === filteredRoundNumber
        })

  if (!series.length) {
    return null
  }

  if (filteredRoundNumber != null) {
    const roundSeries = series
      .filter((entry) => entry.tree === filteredTree && entry.round === filteredRoundNumber)
      .sort((left, right) => left.matchIndex - right.matchIndex)

    if (!roundSeries.length) {
      return null
    }

    const roundBestOf = uniqueBestOfLengths(roundSeries)[0] ?? 1

    return (
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-muted">
            {labelFor(filteredRoundNumber)}
          </h4>
          <BestOfBadge items={roundSeries} />
        </div>
        {/* SIM-470: single-round flat grid — 3-wide desktop via matchupGridClassName */}
        <div className={matchupGridClassName(roundBestOf)}>
          {roundSeries.map((entry) => (
            <BracketMatchupCard
              key={entry.slot}
              node={entry}
              seedByTeamId={seedByTeamId}
              seedLabelByTeamId={seedLabelByTeamId}
              showSeeds={showSeeds}
              higherSeedOnTop={higherSeedOnTop}
            />
          ))}
        </div>
      </div>
    )
  }

  return (
    <div className={`space-y-4 ${useColumnLayout ? 'border border-rule bg-paper-deep/40 p-4 ' : ''}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h4 className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">{title}</h4>
        {layout.fellBackFromTree ? (
          <p className="text-[11px] text-ink-faint">Column layout — this bracket shape could not use a tree cleanly.</p>
        ) : null}
      </div>
      <div className={useColumnLayout ? 'overflow-x-auto pb-1' : '-mx-1 overflow-x-auto px-2 pb-1'}>
        <div
          className="relative min-w-max"
          style={{
            width: layout.width,
            height: Math.max(layout.height, layout.matchHeight) + ROUND_HEADER_OFFSET,
          }}
        >
          {connectorPaths.length ? (
            <svg
              className="pointer-events-none absolute inset-0 text-ink-faint"
              width={layout.width}
              height={Math.max(layout.height, layout.matchHeight) + ROUND_HEADER_OFFSET}
              aria-hidden="true"
            >
              {connectorPaths.map((path, index) => (
                <path key={path + index} d={path} fill="none" stroke="currentColor" strokeWidth="1.5" />
              ))}
            </svg>
          ) : null}
          {visibleRounds.map((roundEntry, roundIndex) => {
            const { round, nodes, collapsedRounds } = roundEntry
            const displayNodes =
              filteredRoundNumber != null && collapsedRounds?.includes(filteredRoundNumber)
                ? nodes.filter((node) => node.round === filteredRoundNumber)
                : nodes
            return (
              <div
                key={`${title}-${collapsedRounds ? collapsedRounds.join('-') : round}`}
                className="absolute top-0"
                style={{ left: roundIndex * (layout.columnWidth + layout.roundGap), width: layout.columnWidth }}
              >
                <div className="mb-3 flex min-h-7 items-center justify-center gap-2 text-center">
                  <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-muted">
                    {filteredRoundNumber != null && collapsedRounds?.includes(filteredRoundNumber)
                      ? labelFor(filteredRoundNumber)
                      : labelForColumn(roundEntry)}
                  </p>
                  <BestOfBadge items={displayNodes} />
                </div>
                <div
                  className="relative"
                  style={{ width: layout.columnWidth, height: Math.max(layout.height, layout.matchHeight) }}
                >
                  {displayNodes.map((node) => (
                    <div
                      key={node.slot}
                      className="absolute left-0"
                      style={{ top: node.top, width: layout.columnWidth, height: layout.matchHeight }}
                    >
                      {/*
                        Slot keeps matchHeight for connector geometry; card hugs content
                        so Bo5/Bo7 no longer stretch an empty band under the rows (SIM-472).
                      */}
                      <BracketMatchupCard
                        node={node}
                        compact
                        seedByTeamId={seedByTeamId}
                        seedLabelByTeamId={seedLabelByTeamId}
                        showSeeds={showSeeds}
                        higherSeedOnTop={higherSeedOnTop}
                      />
                    </div>
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}

/**
 * React component: Bracket Round Column.
 * Stacks vertically so collapsed rounds stay compact instead of a wide horizontal strip.
 */
function BracketRoundColumn({ roundKey, roundGames, maxRoundByTree = {}, apiLabelByKey = {} }) {
  const [expanded, setExpanded] = useCollapsibleExpanded()
  const seriesCount = countSeries(roundGames)
  const roundContentId = `bracket-round-${roundKey.replace(/\W+/g, '-')}`
  const roundLabelText = bracketRoundGroupLabel(roundKey, maxRoundByTree, apiLabelByKey)
  const bestOfLabel = roundBestOfLabel(roundGames)

  return (
    <div
      className={`w-full border border-rule bg-paper-deep transition ${
        expanded ? 'p-4' : 'px-4 py-2.5'
      }`}
    >
      <div className={`flex items-center justify-between gap-3 ${expanded ? 'border-b border-rule pb-3' : ''}`}>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-sm font-semibold text-ink sm:text-base">{roundLabelText}</p>
            {bestOfLabel ? <BestOfBadge items={roundGames} /> : null}
          </div>
          {!expanded ? (
            <p className="mt-0.5 text-[11px] uppercase tracking-[0.18em] text-ink-faint">
              {seriesCount} series
            </p>
          ) : null}
        </div>
        <CollapseToggle
          expanded={expanded}
          onToggle={() => setExpanded((value) => !value)}
          expandedLabel="Hide ▴"
          collapsedLabel="Show ▾"
          ariaControls={roundContentId}
        />
      </div>
      {expanded ? (
        <div id={roundContentId} className="mt-3">
          <SeriesView games={roundGames} collapsibleGames />
        </div>
      ) : null}
    </div>
  )
}

/**
 * React component: Bracket View.
 */
function BracketView({
  games = [],
  seedByTeamId = {},
  seedLabelByTeamId = {},
  preferChartView = true,
  initialRoundFilter = 'all',
  bracketLabels = null,
  higherSeedOnTop = false,
  seedingCaption = null,
}) {
  const [viewMode, setViewMode] = useState(preferChartView ? 'chart' : 'rounds')
  const [roundFilter, setRoundFilter] = useState(initialRoundFilter || 'all')
  const [treeFilter, setTreeFilter] = useState('all')
  const [showSeeds, setShowSeeds] = useState(() => initialShowBracketSeeds())
  const [detailsExpanded, setDetailsExpanded] = useCollapsibleExpanded(false)

  function toggleSeeds() {
    setShowSeeds((previous) => writeShowBracketSeeds(!previous))
  }

  const series = useMemo(() => buildBracketSeries(games), [games])
  const independentGroups = useMemo(() => groupBracketSeriesByIndependentBracket(series), [series])
  const multiBracket = independentGroups.length > 1
  const byTree = useMemo(() => groupBracketSeriesByTree(series), [series])
  const maxRoundByTree = useMemo(() => {
    const totals = {}
    series.forEach((entry) => {
      const tree = entry.tree || 'W'
      totals[tree] = Math.max(totals[tree] || 1, entry.round || 1)
    })
    return totals
  }, [series])
  const apiLabelByKey = useMemo(() => {
    const labels = {}
    series.forEach((entry) => {
      if (!entry.roundLabel) {
        return
      }
      const key = `${entry.tree}|${entry.round}`
      if (!labels[key]) {
        labels[key] = entry.roundLabel
      }
    })
    return labels
  }, [series])
  const activeTrees = TREE_ORDER.filter((tree) => byTree[tree]?.length)

  function labelForBracket(bracketIndex) {
    if (bracketIndex == null) {
      return null
    }
    const named = Array.isArray(bracketLabels) ? bracketLabels[bracketIndex] : null
    return named || `Bracket ${bracketIndex + 1}`
  }

  const roundOptions = useMemo(() => {
    const sourceSeries =
      treeFilter === 'all' ? series : series.filter((entry) => entry.tree === treeFilter)
    const keys = [...new Set(sourceSeries.map((entry) => `${entry.tree}|${entry.round}`))]
    return keys
      .sort((left, right) => {
        const [leftTree, leftRound] = left.split('|')
        const [rightTree, rightRound] = right.split('|')
        if (leftTree !== rightTree) {
          return (TREE_ORDER.indexOf(leftTree) + 1 || 99) - (TREE_ORDER.indexOf(rightTree) + 1 || 99)
        }
        return Number(leftRound) - Number(rightRound)
      })
      .map((key) => {
        const [tree, roundText] = key.split('|')
        const round = Number(roundText)
        const roundSeries = sourceSeries.filter((entry) => entry.tree === tree && entry.round === round)
        const maxRound = maxRoundByTree[tree] ?? round
        const sizeLabel = compactBestOfLabel(uniqueBestOfLengths(roundSeries)[0])
        const base = roundLabel(round, { tree, maxRound, apiLabel: apiLabelByKey[key] || null })
        return {
          round: key,
          label: sizeLabel ? `${base} · ${sizeLabel}` : base,
        }
      })
  }, [series, treeFilter, maxRoundByTree, apiLabelByKey])

  if (!games.length) {
    return (
      <EmptyState
        title="Bracket not populated"
        description="This stage has not generated bracket games yet."
      />
    )
  }

  const totalSeries = series.length
  const roundCountLabel = `${roundOptions.length} round${roundOptions.length === 1 ? '' : 's'}`
  const seriesSizeSummary = roundBestOfLabel(series)

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => setViewMode('chart')}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold uppercase tracking-[0.16em] transition ${
              viewMode === 'chart'
                ? 'bg-paper-deep text-ink ring-1 ring-rule-strong'
                : 'text-ink-muted hover:text-ink'
            }`}
          >
            Bracket
          </button>
          <button
            type="button"
            onClick={() => setViewMode('rounds')}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold uppercase tracking-[0.16em] transition ${
              viewMode === 'rounds'
                ? 'bg-paper-deep text-ink ring-1 ring-rule-strong'
                : 'text-ink-muted hover:text-ink'
            }`}
          >
            By round
          </button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1">
            <button
              type="button"
              onClick={toggleSeeds}
              aria-pressed={showSeeds}
              title={showSeeds ? 'Hide seed numbers' : 'Show seed numbers'}
              className={`rounded-lg px-3 py-1.5 text-xs font-semibold uppercase tracking-[0.16em] transition ${
                showSeeds
                  ? 'bg-paper-deep text-ink ring-1 ring-rule-strong'
                  : 'text-ink-muted hover:text-ink'
              }`}
            >
              Seeds
            </button>
            <HelpTip content={BRACKET_TIPS.seeds} label="About seeds" />
          </span>
          {seriesSizeSummary ? (
            <span className="inline-flex items-center gap-1">
              <BestOfBadge items={series} />
              <HelpTip content={BRACKET_TIPS.seriesLength} label="About series length" />
            </span>
          ) : null}
          {seedingCaption ? (
            <p
              className="font-mono text-xs tracking-wide text-ink-muted"
              data-testid="bracket-seeding-type"
            >
              Seeding: {seedingCaption}
            </p>
          ) : null}
          <p className="text-xs uppercase tracking-[0.18em] text-ink-faint">
            {multiBracket ? `${independentGroups.length} brackets · ` : ''}
            {roundCountLabel} · {totalSeries} series
          </p>
        </div>
      </div>
      <AbbreviationTips
        items={[
          { label: 'TBD', tip: BRACKET_TIPS.tbd },
          { label: 'FT#', tip: BRACKET_TIPS.seriesLength },
          { label: 'G# / Σ', tip: BRACKET_TIPS.gameColumns },
          { label: '(n)', tip: BRACKET_TIPS.losses },
        ]}
      />

      {viewMode === 'chart' ? (
        <div className="space-y-4">
          <BracketTreeFilter trees={activeTrees} activeTree={treeFilter} onChange={setTreeFilter} />
          <BracketRoundFilter rounds={roundOptions} activeRound={roundFilter} onChange={setRoundFilter} />
          <div className="space-y-6">
            {independentGroups.map((group) => {
              const groupByTree = groupBracketSeriesByTree(group.series)
              const groupTrees = (treeFilter === 'all' ? TREE_ORDER : [treeFilter]).filter(
                (tree) => groupByTree[tree]?.length,
              )
              return (
                <div key={group.bracketIndex ?? 'single'} className="space-y-3">
                  {multiBracket ? (
                    <h4 className="text-sm font-semibold uppercase tracking-[0.18em] text-ink-muted">
                      {labelForBracket(group.bracketIndex)}
                    </h4>
                  ) : null}
                  {groupTrees.map((tree) =>
                    tree === 'GF' ? (
                      <GrandFinalsLane
                        key={`${group.bracketIndex ?? 'x'}-${tree}`}
                        title={bracketTreeTitle(tree, { treesPresent: Object.keys(groupByTree) })}
                        series={groupByTree[tree]}
                        roundFilter={roundFilter}
                        seedByTeamId={seedByTeamId}
                        seedLabelByTeamId={seedLabelByTeamId}
                        showSeeds={showSeeds}
                        higherSeedOnTop={higherSeedOnTop}
                      />
                    ) : (
                      <BracketChartLane
                        key={`${group.bracketIndex ?? 'x'}-${tree}`}
                        title={bracketTreeTitle(tree, { treesPresent: Object.keys(groupByTree) })}
                        series={groupByTree[tree]}
                        roundFilter={roundFilter}
                        seedByTeamId={seedByTeamId}
                        seedLabelByTeamId={seedLabelByTeamId}
                        showSeeds={showSeeds}
                        higherSeedOnTop={higherSeedOnTop}
                      />
                    ),
                  )}
                </div>
              )
            })}
          </div>
        </div>
      ) : (
        <div className="space-y-4">
          {independentGroups.map((group) => {
            const groupGames = games.filter((game) => {
              if (group.bracketIndex == null) {
                return true
              }
              return parseBracketSlot(game.bracket_slot).bracketIndex === group.bracketIndex
            })
            return (
              <div key={group.bracketIndex ?? 'single'} className="space-y-2">
                {multiBracket ? (
                  <h4 className="text-sm font-semibold uppercase tracking-[0.18em] text-ink-muted">
                    {labelForBracket(group.bracketIndex)}
                  </h4>
                ) : null}
                {Object.entries(groupBy(groupGames, bracketRoundGroupKey))
                  .sort(([left], [right]) => {
                    const [leftTree, leftRound] = left.split('|')
                    const [rightTree, rightRound] = right.split('|')
                    if (leftTree !== rightTree) {
                      return (TREE_ORDER.indexOf(leftTree) + 1 || 99) - (TREE_ORDER.indexOf(rightTree) + 1 || 99)
                    }
                    return Number(leftRound) - Number(rightRound)
                  })
                  .map(([roundKey, roundGames]) => (
                    <BracketRoundColumn
                      key={`${group.bracketIndex ?? 'x'}-${roundKey}`}
                      roundKey={roundKey}
                      roundGames={roundGames}
                      maxRoundByTree={maxRoundByTree}
                      apiLabelByKey={apiLabelByKey}
                    />
                  ))}
              </div>
            )
          })}
        </div>
      )}

      <div className="border-t border-rule pt-3">
        <div className="flex justify-end">
          <CollapseToggle
            expanded={detailsExpanded}
            onToggle={() => setDetailsExpanded((value) => !value)}
            expandedLabel="Hide game details ▴"
            collapsedLabel="Show game details ▾"
            ariaControls="bracket-game-details"
          />
        </div>
        {detailsExpanded ? (
          <div id="bracket-game-details" className="mt-3">
            <SeriesView games={games} collapsibleGames />
          </div>
        ) : null}
      </div>
    </div>
  )
}

export default BracketView
