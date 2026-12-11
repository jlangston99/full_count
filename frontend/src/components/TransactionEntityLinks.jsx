/*
 * FILE GUIDE — TransactionEntityLinks.jsx
 * What this is: Deep-link helpers for transaction ledger rows.
 * What the user sees: Clickable player and club names in transaction tables.
 * API endpoints: None — consumes GET /api/transactions row shape (player_id, team_id).
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import EntityLink from './EntityLink.jsx'
import TeamMark from './TeamMark.jsx'
import { entityPath } from '../lib/entityPath.js'
import { transactionPlayerId, transactionTeamId } from '../lib/transactionEntityIds.js'

/**
 * Link to player profile when a transaction row references a player.
 */
export function TransactionPlayerLink({ row, className }) {
  const playerId = transactionPlayerId(row)
  if (playerId == null || playerId === '') {
    return '—'
  }
  const name = row.player?.name || `Player ${playerId}`
  return (
    <EntityLink type="player" id={playerId} className={className}>
      {name}
    </EntityLink>
  )
}

/**
 * Link to club/national team profile when a transaction row references a team.
 */
export function TransactionTeamLink({
  row,
  size = 'xs',
  showName = true,
  fallbackClassName = 'font-semibold text-cyan-200 hover:text-cyan-100',
}) {
  const teamId = transactionTeamId(row)
  if (teamId == null || teamId === '') {
    return '—'
  }

  const team = row.team ? { ...row.team, id: teamId } : null
  const isNational = Boolean(team?.is_national)
  if (team) {
    return <TeamMark team={team} size={size} showName={showName} link />
  }

  const path = entityPath('team', teamId, { isNational })
  if (!path) {
    return '—'
  }

  return (
    <Link to={path} className={fallbackClassName}>
      {`Team ${teamId}`}
    </Link>
  )
}
