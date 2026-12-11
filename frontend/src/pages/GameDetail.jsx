/*
 * FILE GUIDE — GameDetail.jsx
 * What this is: Single game box score and play-by-play.
 * What the user sees: Linescore, box score, and full game log.
 * API endpoints: GET /api/games/:id, /api/games/:id/log
 */
// --- Section: Imports ---
import { useParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import BoxScore from '../components/BoxScore.jsx'
import EntityLink from '../components/EntityLink.jsx'
import GameLog from '../components/GameLog.jsx'
import Linescore from '../components/Linescore.jsx'
import MatchupMark from '../components/MatchupMark.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { useJson } from '../lib/api.js'
import { formatSimWhen, getBrandPanelStyle, getMatchupCardStyle, teamName } from '../lib/format.js'

/**
 * Single game box score and play-by-play page.
 */
function GameDetail() {
  const { gameId } = useParams()
  const game = useJson(`/api/games/${gameId}`, { deps: [gameId] })
  const log = useJson(`/api/games/${gameId}/log`, { deps: [gameId] })

  if ((game.loading || log.loading) && !game.data) {
    return <LoadingState label="Loading game file..." />
  }

  if (game.error || log.error) {
    return <ErrorState error={game.error || log.error} onRetry={() => [game, log].forEach((query) => query.reload())} />
  }

  if (!game.data) {
    return <EmptyState title="Game missing" description="The requested game could not be found." />
  }

  return (
    <div className="space-y-6">
      <div
        className="border border-rule bg-paper-raised p-5"
        style={getMatchupCardStyle(game.data.away_team, game.data.home_team)}
      >
        <MatchupMark
          awayTeam={game.data.away_team}
          homeTeam={game.data.home_team}
          size="sm"
          score={`${game.data.away_score} - ${game.data.home_score}`}
          linkTeams
        />
      </div>

      <PageHeader
        showBack
        backFallback="/calendar"
        eyebrow="Game Detail"
        title={
          <span className="inline-flex flex-wrap items-baseline gap-x-2">
            <EntityLink
              type="team"
              id={game.data.away_team?.id}
              isNational={Boolean(game.data.away_team?.is_national)}
              className="text-inherit hover:text-link-hover"
            >
              {teamName(game.data.away_team)}
            </EntityLink>
            <span className="text-ink-muted">at</span>
            <EntityLink
              type="team"
              id={game.data.home_team?.id}
              isNational={Boolean(game.data.home_team?.is_national)}
              className="text-inherit hover:text-link-hover"
            >
              {teamName(game.data.home_team)}
            </EntityLink>
          </span>
        }
        subtitle={
          game.data.ballpark_name
            ? `Played at ${game.data.ballpark_name} (${game.data.venue_label}).`
            : game.data.venue_label
              ? `Played in ${game.data.venue_label}.`
              : 'Single-game report with linescore, player box, and play-by-play log.'
        }
        meta={[
          { label: 'Day', value: formatSimWhen(game.data), tone: 'accent' },
          {
            label: 'Status',
            value:
              game.data.inning_scores?.ended_reason === 'parent_win'
                ? game.data.inning_scores?.result_note || game.data.result_note || 'The parent team always wins.'
                : game.data.inning_scores?.ended_reason === 'mercy_rule'
                  ? 'Final (mercy)'
                  : game.data.status,
          },
          { label: 'Type', value: game.data.game_type_label || game.data.game_type },
          ...(game.data.ballpark_name
            ? [
                {
                  label: 'Ballpark',
                  value: game.data.ballpark_name,
                  ...(game.data.ballpark_id ? { to: `/parks/${game.data.ballpark_id}` } : {}),
                },
              ]
            : []),
          ...(game.data.venue_label ? [{ label: 'Venue', value: game.data.venue_label }] : []),
          ...(game.data.league_id
            ? [{ label: 'League', value: String(game.data.league_id), to: `/leagues/${game.data.league_id}` }]
            : []),
          ...(game.data.tournament_id
            ? [{
                label: 'Tournament',
                value: String(game.data.tournament_id),
                to: `/tournaments/${game.data.tournament_id}`,
                tone: 'warning',
              }]
            : []),
        ]}
      />

      <div className="border border-rule bg-paper-raised p-5">
        <div className="flex flex-col gap-5 lg:flex-row lg:items-start lg:justify-between">
          <div className="grid min-w-0 flex-1 gap-3 md:grid-cols-3">
            <div
              className="min-w-0 border border-rule bg-paper-deep p-4"
              style={getBrandPanelStyle(game.data.away_team)}
            >
              <div className="min-w-0">
                <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">Away</p>
                <div className="mt-2">
                  <TeamMark team={game.data.away_team} size="md" showName link brandLabel={false} />
                </div>
              </div>
              <p className="mt-4 text-3xl font-semibold text-ink">{game.data.away_score ?? '-'}</p>
            </div>

            <div className="min-w-0 border border-rule bg-paper-deep p-4 text-center">
              <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">Final</p>
              <p className="mt-4 text-3xl font-semibold text-ink">
                {game.data.away_score ?? '-'} - {game.data.home_score ?? '-'}
              </p>
              <p className="mt-2 text-xs uppercase tracking-[0.18em] text-ink-muted">
                {game.data.inning_scores?.ended_reason === 'parent_win'
                  ? game.data.inning_scores?.result_note ||
                    game.data.result_note ||
                    'The parent team always wins.'
                  : game.data.inning_scores?.ended_reason === 'mercy_rule'
                    ? 'Final — mercy rule'
                    : game.data.status}
              </p>
            </div>

            <div
              className="min-w-0 border border-rule bg-paper-deep p-4"
              style={getBrandPanelStyle(game.data.home_team)}
            >
              <div className="min-w-0">
                <p className="text-xs font-semibold uppercase tracking-[0.22em] text-ink-faint">Home</p>
                <div className="mt-2">
                  <TeamMark team={game.data.home_team} size="md" showName link brandLabel={false} />
                </div>
              </div>
              <p className="mt-4 text-3xl font-semibold text-ink">{game.data.home_score ?? '-'}</p>
            </div>
          </div>
        </div>
      </div>

      <Panel title="Linescore" subtitle="Runs by inning and final result.">
        <Linescore game={game.data} />
      </Panel>

      <Panel title="Box Score" subtitle="Player offensive and pitching lines for both clubs.">
        <BoxScore
          boxScore={game.data.box_score}
          homeTeam={game.data.home_team}
          awayTeam={game.data.away_team}
          notes={game.data.availability_notes}
        />
      </Panel>

      <Panel title="Game Log" subtitle="Sequential play-by-play events.">
        <GameLog events={log.data || []} />
      </Panel>
    </div>
  )
}

export default GameDetail
