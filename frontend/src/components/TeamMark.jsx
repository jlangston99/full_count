/*
 * FILE GUIDE — TeamMark.jsx
 * What this is: Logo plus team name/abbreviation, optionally linked.
 * What the user sees: Team identity in tables, schedules, and matchups.
 * API endpoints: None
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import LogoBadge from './LogoBadge.jsx'
import { entityPath } from '../lib/entityPath.js'
import {
  brandIdentityTextStyle,
  formatTeamNameParts,
  teamName,
} from '../lib/format.js'

/** Compact matchup label budget shared by Bracket + Series TeamNameText. */
export const TEAM_NAME_MAX_CHARS = 20

/**
 * Bold full visible team label (location + nickname / ABR forms) for matchups (SIM-431).
 * Capped at TEAM_NAME_MAX_CHARS (SIM-420 ladder). Optional multi-elim loss suffix stays
 * outside the bold span and outside the char budget.
 */
export function TeamNameText({
  team,
  lossCount = null,
  nameClassName = 'font-bold',
}) {
  const { location, nick } = formatTeamNameParts(team, { maxChars: TEAM_NAME_MAX_CHARS })
  const lossSuffix =
    lossCount != null && Number.isFinite(Number(lossCount)) ? ` (${Number(lossCount)})` : null
  const label = [location, nick].filter(Boolean).join(' ')

  return (
    <>
      <span title={teamName(team)} className={nameClassName} style={brandIdentityTextStyle(team)}>
        {location ? (
          <>
            {location}
            {nick ? ' ' : null}
            {nick}
          </>
        ) : (
          label
        )}
      </span>
      {lossSuffix}
    </>
  )
}

/**
 * Show team logo and label, optionally as a link to team detail.
 */
function TeamMark({
  team,
  size = 'sm',
  showName = false,
  logoOnly = false,
  link = false,
  brandLabel = true,
  className = '',
  labelClassName = 'font-semibold',
}) {
  if (!team) {
    return <span className="text-ink-faint">-</span>
  }

  const label = showName ? null : team.abbreviation || teamName(team)
  const labelStyle = brandLabel ? brandIdentityTextStyle(team) : undefined
  const content = (
    <div className={`flex min-w-0 items-center gap-2.5 ${className}`}>
      <LogoBadge entity={team} size={size} shape={size === 'xs' ? 'rounded-lg' : 'rounded-xl'} />
      {logoOnly ? null : (
        <span
          className={`${labelClassName} ${showName ? 'break-words' : ''}`}
          style={labelStyle}
          title={teamName(team)}
        >
          {showName ? <TeamNameText team={team} /> : label}
        </span>
      )}
    </div>
  )

  const teamPath = link ? entityPath('team', team.id, { isNational: Boolean(team.is_national) }) : null
  if (teamPath) {
    return (
      <Link to={teamPath} className="text-inherit no-underline">
        {content}
      </Link>
    )
  }

  return content
}

export default TeamMark
