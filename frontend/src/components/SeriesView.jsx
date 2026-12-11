/*
 * FILE GUIDE — SeriesView.jsx
 * What this is: Best-of series game list between two teams.
 * What the user sees: Tennis/box-score per-game runs plus expandable game details.
 * API endpoints: None
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import { useCollapsibleExpanded } from '../lib/collapsePrefs.js'
import MatchupMark from './MatchupMark.jsx'
import TeamMark from './TeamMark.jsx'
import PillBadge from './PillBadge.jsx'
import { CollapseToggle } from './CollapsibleSection.jsx'
import { buildSeriesScoreColumns, summarizeSeriesGames } from '../lib/bracketLayout.js'
import { formatSimWhen, getBrandPanelStyle, getMatchupCardStyle, groupBy } from '../lib/format.js'

/**
 * React component: Team Line with tennis/box-score game columns + series total.
 */
function TeamLine({ team, wins, scoreColumns = [], scoreKey = 'topScore', wonKey = 'topWon' }) {
  return (
    <div
      className="flex items-stretch border border-rule bg-paper-deep"
      style={getBrandPanelStyle(team)}
    >
      <div className="flex min-w-0 flex-1 items-center gap-3 px-3 py-2">
        <TeamMark team={team} size="md" showName link brandLabel={false} className="min-w-0 flex-1" />
      </div>
      <div className="flex shrink-0 items-stretch border-l border-rule/70">
        {scoreColumns.map((column) => {
          const value = column[scoreKey]
          const content = (
            <span
              className={`flex h-full min-w-[1.75rem] items-center justify-center px-1.5 text-sm tabular-nums text-ink ${
                column.played && column[wonKey] ? 'font-bold' : value == null ? 'opacity-45' : 'opacity-90'
              }`}
            >
              {value == null ? '—' : value}
            </span>
          )
          return (
            <div
              key={column.gameNumber}
              className="flex items-stretch border-r border-rule/50 last:border-r-0"
            >
              {column.gameId ? (
                <Link
                  to={`/games/${column.gameId}`}
                  className="flex h-full items-stretch hover:bg-black/10"
                  onClick={(event) => event.stopPropagation()}
                >
                  {content}
                </Link>
              ) : (
                content
              )}
            </div>
          )
        })}
        <div className="flex min-w-[2rem] items-center justify-center border-l border-rule bg-black/5 px-2">
          <p className="text-lg font-semibold tabular-nums text-ink">{wins ?? 0}</p>
        </div>
      </div>
    </div>
  )
}

function matchupKey(item) {
  const game = item.game || item
  const awayId = game.away_team?.id ?? item.away_team_id
  const homeId = game.home_team?.id ?? item.home_team_id
  if (awayId == null || homeId == null) {
    return 'unknown'
  }
  return `${Math.min(awayId, homeId)}-${Math.max(awayId, homeId)}`
}

function roundMetaLabel(item) {
  const parts = []
  const roundNumber = Number(item.round_number)
  if (Number.isFinite(roundNumber) && roundNumber > 0) {
    parts.push(roundNumber >= 100 ? 'Tiebreaker' : `Round ${roundNumber}`)
  }
  if (item.series_game_number) {
    parts.push(`Game ${item.series_game_number}`)
  }
  return parts.join(' · ')
}

/**
 * Series Group Key.
 */
function seriesGroupKey(item) {
  const slot = String(item.bracket_slot || '')
  if (slot.startsWith('TB-') || !item.bracket_slot) {
    if (item.round_number != null && item.round_number !== '') {
      return `round-${item.round_number}`
    }
  }
  if (item.bracket_slot) {
    return item.bracket_slot
  }
  return 'series'
}

/**
 * Series Group Label.
 */
function seriesGroupLabel(key, slotGames = []) {
  if (key.startsWith('round-')) {
    const roundNumber = Number(key.replace('round-', ''))
    const allTiebreakers = slotGames.every(
      (item) => item.is_tiebreaker || (item.game || item).game_type === 'tiebreaker',
    )
    if (roundNumber >= 100 || (allTiebreakers && !(roundNumber > 1 && roundNumber < 100))) {
      return 'Tiebreaker'
    }
    return `Round ${roundNumber}`
  }
  if (key.startsWith('TB-')) {
    return 'Tiebreaker'
  }
  return key
}

function sortSeriesSlots(leftKey, rightKey) {
  const leftRound = leftKey.startsWith('round-') ? Number(leftKey.replace('round-', '')) : Number.POSITIVE_INFINITY
  const rightRound = rightKey.startsWith('round-') ? Number(rightKey.replace('round-', '')) : Number.POSITIVE_INFINITY
  if (leftRound !== rightRound) {
    return leftRound - rightRound
  }
  return leftKey.localeCompare(rightKey)
}

/**
 * React component: Series Slot.
 */
function SeriesSlot({ slot, slotGames, collapsibleGames }) {
  const [gamesExpanded, setGamesExpanded] = useCollapsibleExpanded(!collapsibleGames)
  const firstGame = slotGames[0].game || slotGames[0]
  const seriesWins = summarizeSeriesGames(slotGames)
  const isSingleMatchup = new Set(slotGames.map(matchupKey)).size <= 1
  const gamesListId = `series-games-${slot.replace(/\W+/g, '-')}`
  const gameCountLabel = `${slotGames.length} game${slotGames.length === 1 ? '' : 's'}`
  const configuredBestOf = Number(slotGames.find((item) => item.best_of != null)?.best_of) || null
  const scoreColumns = isSingleMatchup
    ? buildSeriesScoreColumns(slotGames, configuredBestOf, {
        topTeamId: firstGame.away_team?.id,
        bottomTeamId: firstGame.home_team?.id,
      })
    : []
  const slotStyle =
    isSingleMatchup && firstGame.away_team && firstGame.home_team
      ? getMatchupCardStyle(firstGame.away_team, firstGame.home_team)
      : undefined

  return (
    <div className="border border-rule bg-paper-deep p-4" style={slotStyle}>
      <div className="mb-4 flex items-center justify-between gap-3">
        <p className="text-sm font-semibold uppercase tracking-[0.2em] text-link">
          {seriesGroupLabel(slot, slotGames)}
        </p>
        {collapsibleGames ? (
          <CollapseToggle
            expanded={gamesExpanded}
            onToggle={() => setGamesExpanded((value) => !value)}
            expandedLabel="Hide details ▴"
            collapsedLabel={`${gameCountLabel} ▾`}
            ariaControls={gamesListId}
          />
        ) : (
          <p className="text-xs uppercase tracking-[0.22em] text-ink-faint">{gameCountLabel}</p>
        )}
      </div>
      {isSingleMatchup ? (
        <div className="grid gap-2">
          {scoreColumns.length > 1 ? (
            <div className="flex items-stretch text-[9px] font-bold uppercase tracking-[0.14em] text-ink-faint">
              <div className="min-w-0 flex-1" />
              <div className="flex shrink-0 items-stretch border-l border-rule/70">
                {scoreColumns.map((column) => (
                  <div
                    key={`h-${column.gameNumber}`}
                    className="flex min-w-[1.75rem] items-center justify-center border-r border-rule/50 px-1 last:border-r-0"
                  >
                    G{column.gameNumber}
                  </div>
                ))}
                <div className="flex min-w-[2rem] items-center justify-center border-l border-rule px-2">
                  Σ
                </div>
              </div>
            </div>
          ) : null}
          <TeamLine
            team={firstGame.away_team}
            wins={seriesWins[firstGame.away_team?.id] || 0}
            scoreColumns={scoreColumns}
            scoreKey="topScore"
            wonKey="topWon"
          />
          <TeamLine
            team={firstGame.home_team}
            wins={seriesWins[firstGame.home_team?.id] || 0}
            scoreColumns={scoreColumns}
            scoreKey="bottomScore"
            wonKey="bottomWon"
          />
        </div>
      ) : null}
      {!collapsibleGames || gamesExpanded ? (
        <div id={gamesListId} className="mt-4 space-y-2">
          {slotGames.map((item) => {
            const game = item.game || item
            const isTiebreaker = item.is_tiebreaker || game.game_type === 'tiebreaker'
            const roundLabel = roundMetaLabel(item)
            return (
              <Link
                key={game.id}
                to={`/games/${game.id}`}
                className="flex items-center justify-between border border-rule bg-paper-raised px-3 py-2 text-sm transition hover:border-rule-strong hover:bg-paper-deep"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <MatchupMark
                      awayTeam={game.away_team}
                      homeTeam={game.home_team}
                      size="game"
                      score={`${game.away_score} - ${game.home_score}`}
                    />
                    {isTiebreaker ? <PillBadge value="Tiebreaker" tone="accent" /> : null}
                  </div>
                  <p className="mt-1 text-xs uppercase tracking-[0.18em] text-ink-faint">
                    {[roundLabel, formatSimWhen(game), game.status].filter(Boolean).join(' · ')}
                    {game.venue_label || game.ballpark_name || game.home_venue_city
                      ? ` · ${game.ballpark_name || game.venue_label || [game.home_venue_city, game.venue_country].filter(Boolean).join(', ')}`
                      : ''}
                  </p>
                </div>
              </Link>
            )
          })}
        </div>
      ) : null}
    </div>
  )
}

/**
 * React component: Series View.
 */
function SeriesView({
  games = [],
  title = null,
  collapsibleGames = false,
  collapsibleSection = false,
}) {
  const [sectionExpanded, setSectionExpanded] = useCollapsibleExpanded(!collapsibleSection)

  if (!games.length) {
    return null
  }

  const bySlot = groupBy(games, seriesGroupKey)
  const slots = Object.entries(bySlot).sort(([left], [right]) => sortSeriesSlots(left, right))
  const gameCountLabel = `${games.length} game${games.length === 1 ? '' : 's'}`
  const sectionContentId = title ? `series-section-${title.replace(/\W+/g, '-')}` : undefined

  return (
    <div className="space-y-4">
      {title ? (
        <div className="flex items-center justify-between gap-3">
          <h3 className="text-base font-semibold text-ink">{title}</h3>
          {collapsibleSection ? (
            <CollapseToggle
              expanded={sectionExpanded}
              onToggle={() => setSectionExpanded((value) => !value)}
              expandedLabel="Hide games ▴"
              collapsedLabel={`${gameCountLabel} ▾`}
              ariaControls={sectionContentId}
            />
          ) : null}
        </div>
      ) : null}
      {!collapsibleSection || sectionExpanded ? (
        <div id={sectionContentId} className="space-y-4">
          {slots.map(([slot, slotGames]) => (
            <SeriesSlot key={slot} slot={slot} slotGames={slotGames} collapsibleGames={collapsibleGames} />
          ))}
        </div>
      ) : null}
    </div>
  )
}

export default SeriesView
