/*
 * FILE GUIDE — transactionEntityIds.js
 * What this is: Pure transaction row id resolvers.
 * What the user sees: (none directly — TransactionEntityLinks.jsx uses these).
 * API endpoints: None
 */

/** Resolve player id from API row — prefer top-level player_id (matches other pages). */
export function transactionPlayerId(row) {
  return row?.player_id ?? row?.player?.id ?? null
}

/** Resolve club team id from API row — prefer top-level team_id (not club_id). */
export function transactionTeamId(row) {
  return row?.team_id ?? row?.team?.id ?? null
}