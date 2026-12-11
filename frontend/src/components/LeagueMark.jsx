/*
 * FILE GUIDE — LeagueMark.jsx
 * What this is: Logo plus league name, optionally linked to detail.
 * What the user sees: League identity in lists and headers.
 * API endpoints: None
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import LogoBadge from './LogoBadge.jsx'
import { entityPath } from '../lib/entityPath.js'

/**
 * Show league logo and name, optionally linked to league detail.
 */
function LeagueMark({ league, size = 'sm', showName = true, link = false, className = '' }) {
  if (!league) {
    return <span className="text-ink-faint">-</span>
  }

  const label = showName ? league.name || league.abbreviation : league.abbreviation || league.name
  const content = (
    <div className={`flex min-w-0 items-center gap-2.5 ${className}`}>
      <LogoBadge entity={league} size={size} shape={size === 'xs' ? 'rounded-lg' : 'rounded-xl'} />
      <span className="break-words font-semibold text-ink" title={league.name}>
        {label}
      </span>
    </div>
  )

  const leaguePath = link ? entityPath('league', league.id) : null
  if (leaguePath) {
    return (
      <Link to={leaguePath} className="transition hover:text-link-hover">
        {content}
      </Link>
    )
  }

  return content
}

export default LeagueMark
