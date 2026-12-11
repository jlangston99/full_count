/*
 * FILE GUIDE — NationMark.jsx
 * What this is: Compact nationality display with nation logo and name/abbr.
 * What the user sees: One or more citizenship marks on player profiles.
 * API endpoints: None; uses nation fields from player payloads.
 */
import { Link } from 'react-router-dom'

import LogoBadge from './LogoBadge.jsx'
import { entityPath } from '../lib/entityPath.js'

/**
 * Resolve /nations/:nationId when a nation id is present on the entry.
 */
function nationHref(nation) {
  if (!nation) return null
  if (nation.nation_id != null) {
    return entityPath('nation', nation.nation_id)
  }
  if (nation.id != null && !nation.team_id) {
    return entityPath('nation', nation.id)
  }
  // Prefer nation almanac when both ids exist; fall back to nation_id-shaped id.
  if (nation.id != null) {
    return entityPath('nation', nation.id)
  }
  return null
}

/**
 * Show a nation logo and label. Links to the nation almanac when nation_id is present.
 */
function NationMark({
  nation,
  size = 'xs',
  showName = true,
  className = '',
  link = true,
}) {
  if (!nation) {
    return <span className="text-ink-faint">Unknown</span>
  }

  const label = showName ? nation.name : nation.abbreviation || nation.name
  const entity = {
    name: nation.name,
    abbreviation: nation.abbreviation,
    logo_path: nation.logo_path,
    logo_paths: nation.logo_paths,
  }
  const content = (
    <div className={`flex min-w-0 items-center gap-2 ${className}`}>
      <LogoBadge entity={entity} size={size} shape={size === 'xs' ? 'rounded-lg' : 'rounded-xl'} />
      <span
        className={`truncate font-semibold ${link && nationHref(nation) ? 'text-link' : 'text-ink'}`}
        title={nation.name}
      >
        {label}
      </span>
    </div>
  )

  const href = link ? nationHref(nation) : null
  if (href) {
    return (
      <Link to={href} className="inline-flex min-w-0 transition hover:text-link-hover" title={`Open ${nation.name}`}>
        {content}
      </Link>
    )
  }

  return content
}

/**
 * Render primary + secondary nationalities as a row of nation marks.
 */
export function NationalitiesMark({ nationalities, fallbackLabel, size = 'xs', className = '' }) {
  const entries = Array.isArray(nationalities) ? nationalities.filter(Boolean) : []
  if (!entries.length) {
    return <span className="text-ink-faint">{fallbackLabel || 'Unknown'}</span>
  }

  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 ${className}`}>
      {entries.map((entry, index) => (
        <div key={`${entry.nation_id || entry.team_id || entry.name}-${index}`} className="flex items-center gap-2">
          {index > 0 ? <span className="text-ink-faint">/</span> : null}
          <NationMark nation={entry} size={size} showName />
        </div>
      ))}
    </div>
  )
}

export default NationMark
