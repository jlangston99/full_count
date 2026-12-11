/*
 * FILE GUIDE — MatchupMark.jsx
 * What this is: Away @ Home matchup with optional score and game link.
 * What the user sees: Compact matchup line on schedules and results.
 * API endpoints: None; links to /games/:id
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import TeamMark from './TeamMark.jsx'

/**
 * Show away @ home teams with optional score and game link.
 */
function MatchupMark({
  awayTeam,
  homeTeam,
  gameId,
  size = 'xs',
  score = null,
  className = '',
  linkTeams = false,
}) {
  // Avoid nested links when the whole matchup already targets a game.
  const teamsLinked = Boolean(linkTeams && !gameId)
  const content = (
    <div className={`flex min-w-0 flex-wrap items-center gap-2 ${className}`}>
      <TeamMark team={awayTeam} size={size} brandLabel link={teamsLinked} />
      <span className="text-[10px] font-semibold uppercase tracking-[0.2em] text-ink-faint">at</span>
      <TeamMark team={homeTeam} size={size} brandLabel link={teamsLinked} />
      {score !== null && score !== undefined ? (
        <span className="ml-1 text-sm font-semibold tabular-nums text-ink">{score}</span>
      ) : null}
    </div>
  )

  if (gameId) {
    return (
      <Link to={`/games/${gameId}`} className="inline-flex transition hover:opacity-90">
        {content}
      </Link>
    )
  }

  return content
}

export default MatchupMark
