/*
 * FILE GUIDE — EntityLink.jsx
 * What this is: Text link to team/player/league/tournament/nation detail.
 * What the user sees: Clickable entity names that jump to the entity page.
 * API endpoints: None
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import { entityPath } from '../lib/entityPath.js'

const DEFAULT_CLASS = 'font-semibold text-link hover:text-link-hover'

/**
 * Link an entity name when an id is available; otherwise render plain text.
 */
function EntityLink({
  type,
  id,
  children,
  className = DEFAULT_CLASS,
  isNational = false,
  title,
}) {
  const path = entityPath(type, id, { isNational })
  if (!path) {
    return <span className={className}>{children}</span>
  }
  return (
    <Link to={path} className={`transition ${className}`} title={title}>
      {children}
    </Link>
  )
}

export default EntityLink
