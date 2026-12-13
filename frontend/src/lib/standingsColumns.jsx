/*
 * FILE GUIDE — standingsColumns.jsx
 * What this is: Shared column definitions for standings DataTables.
 * What the user sees: Abbr, logo, club name/nickname, W-L, Win%, GB, power, and runs.
 * API endpoints: None
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import CityText from '../components/CityText.jsx'
import { brandIdentityTextStyle, formatRecord, formatWinPct } from '../lib/format.js'
import { formatClubNameWithSpot } from './standings.js'
import { entityPath } from './entityPath.js'
import TeamMark from '../components/TeamMark.jsx'
import { LIST_ABBR_COLUMN } from './listColumns.jsx'
import { STANDINGS_TIPS } from './gameplayFieldTips.js'

// --- Section: Constants ---
export const STANDINGS_WIN_PCT_COLUMN = {
  key: 'win_pct',
  header: 'Win%',
  title: STANDINGS_TIPS.winPct,
  tip: STANDINGS_TIPS.winPct,
  sortAccessor: (row) => formatWinPct(row, { asNumber: true }),
  render: (row) => formatWinPct(row),
}

/** City under club name — semantic city role, not row brand paint (SIM-513). */
function ClubCitySecondary({ city }) {
  if (!city) {
    return null
  }
  return (
    <CityText as="div" className="text-xs font-normal" title={city}>
      {city}
    </CityText>
  )
}

function ClubNameCell({ row }) {
  const path = entityPath('team', row.id, { isNational: Boolean(row.is_national) })
  // SIM-369: live X/WC as em-dash suffix, same color as the club name.
  const name = formatClubNameWithSpot(row)
  const label = (
    <div className="min-w-0">
      <span className="font-bold" title={name} style={brandIdentityTextStyle(row)}>
        {name}
      </span>
      <ClubCitySecondary city={row.city} />
    </div>
  )
  return path ? (
    <Link to={path} className="min-w-0 no-underline" style={{ color: 'inherit' }}>
      {label}
    </Link>
  ) : (
    label
  )
}

export const STANDINGS_STAT_COLUMNS = [
  LIST_ABBR_COLUMN,
  {
    key: 'logo',
    header: 'Logo',
    sortable: false,
    render: (row) => <TeamMark team={row} size="sm" logoOnly link />,
  },
  {
    key: 'name',
    header: 'Club name',
    sortAccessor: (row) => row.name || '',
    render: (row) => <ClubNameCell row={row} />,
  },
  {
    key: 'nick_name',
    header: 'Club nickname',
    sortAccessor: (row) => row.nick_name || '',
    render: (row) => (
      <span className="font-bold" style={brandIdentityTextStyle(row)}>
        {row.nick_name || '—'}
      </span>
    ),
  },
  {
    key: 'record',
    header: 'W-L',
    sortAccessor: (row) => (row.wins || 0) - (row.losses || 0),
    render: (row) => formatRecord(row.wins, row.losses),
  },
  STANDINGS_WIN_PCT_COLUMN,
  {
    key: 'games_back',
    header: 'GB',
    title: STANDINGS_TIPS.gamesBack,
    tip: STANDINGS_TIPS.gamesBack,
    sortAccessor: (row) => row.games_back ?? 99,
    render: (row) => {
      const gb = row.games_back
      if (gb == null || gb === 0) {
        return '—'
      }
      return gb
    },
  },
  {
    key: 'power_rating',
    header: 'Power',
    title: STANDINGS_TIPS.power,
    tip: STANDINGS_TIPS.power,
    sortAccessor: (row) => row.power_rating ?? 0,
    render: (row) => (row.power_rating != null ? Math.round(row.power_rating) : '—'),
  },
  {
    key: 'power_rank',
    header: 'Pwr#',
    title: STANDINGS_TIPS.powerRank,
    tip: STANDINGS_TIPS.powerRank,
    sortAccessor: (row) => row.power_rank ?? 9999,
    render: (row) => row.power_rank ?? '—',
  },
  {
    key: 'runs_scored',
    header: 'R',
    title: STANDINGS_TIPS.runs,
    tip: STANDINGS_TIPS.runs,
    sortAccessor: (row) => row.runs_scored ?? 0,
    render: (row) => row.runs_scored ?? '—',
  },
  {
    key: 'runs_allowed',
    header: 'RA',
    title: STANDINGS_TIPS.runsAllowed,
    tip: STANDINGS_TIPS.runsAllowed,
    sortAccessor: (row) => row.runs_allowed ?? 0,
    render: (row) => row.runs_allowed ?? '—',
  },
  {
    key: 'run_diff',
    header: 'RDiff',
    title: STANDINGS_TIPS.runDiff,
    tip: STANDINGS_TIPS.runDiff,
    sortAccessor: (row) => row.run_diff ?? 0,
    render: (row) => (row.run_diff != null ? (row.run_diff > 0 ? `+${row.run_diff}` : String(row.run_diff)) : '—'),
  },
]