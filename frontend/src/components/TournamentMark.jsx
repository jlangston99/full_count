/*
 * FILE GUIDE — TournamentMark.jsx
 * What this is: Logo plus tournament name, optionally linked to detail.
 * What the user sees: Tournament identity in berth sources and lists.
 * API endpoints: None
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import LogoBadge from './LogoBadge.jsx'

/**
 * Show tournament logo and name, optionally linked to tournament detail.
 */
function TournamentMark({ tournament, size = 'sm', showName = true, link = false, className = '' }) {
  if (!tournament) {
    return <span className="text-ink-faint">-</span>
  }

  const label = showName
    ? tournament.name || tournament.abbreviation
    : tournament.abbreviation || tournament.name
  const content = (
    <div className={`flex min-w-0 items-center gap-2.5 ${className}`}>
      <LogoBadge entity={tournament} size={size} shape={size === 'xs' ? 'rounded-lg' : 'rounded-xl'} />
      <span className="break-words font-semibold text-ink" title={tournament.name}>
        {label}
      </span>
    </div>
  )

  if (!link || tournament.id == null) {
    return content
  }
  return (
    <Link to={`/tournaments/${tournament.id}`} className="transition hover:text-link-hover">
      {content}
    </Link>
  )
}

export default TournamentMark