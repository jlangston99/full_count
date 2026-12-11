/*
 * FILE GUIDE — listColumns.jsx
 * What this is: Reusable DataTable columns for team and league lists.
 * What the user sees: Abbr, city, state/province, country, team, and league columns.
 * API endpoints: None
 */
// --- Section: Imports ---
import { Link } from 'react-router-dom'

import CityText from '../components/CityText.jsx'
import TeamMark from '../components/TeamMark.jsx'
import { brandIdentityTextStyle } from './format.js'

/**
 * City, region abbr, country abbr string for a team or nation list row.
 */
function formatListLocation(row) {
  if (row.location_label) {
    return row.location_label
  }
  const city = row.city_geography_match === false && row.city ? `${row.city}*` : row.city
  const region = row.region_abbreviation
  const country = row.country_abbreviation || row.country
  const parts = []
  if (city) {
    parts.push(city)
  }
  if (region && region !== country) {
    parts.push(region)
  }
  if (country) {
    parts.push(country)
  }
  return parts.join(', ') || '—'
}

/**
 * Monospace abbreviation cell for DataTable abbr column.
 */
export function AbbrCell({ value, title, entity = null }) {
  return (
    <span
      className="font-mono text-base font-semibold tracking-wide"
      title={title || undefined}
      style={entity ? brandIdentityTextStyle(entity) : undefined}
    >
      {value || '—'}
    </span>
  )
}

export const LIST_ABBR_COLUMN = {
  key: 'abbreviation',
  header: 'Abbr',
  render: (row) => (
    <AbbrCell value={row.abbreviation || row.league_abbreviation} entity={row} />
  ),
}

export const LIST_CITY_COLUMN = {
  key: 'city',
  header: 'City',
  render: (row) => {
    const city = row.is_national ? row.city || row.location_label?.split(',')[0]?.trim() : row.city || row.name
    if (!city) {
      return '—'
    }
    if (row.is_national) {
      return city
    }
    return row.city_geography_match === false ? (
      <CityText as="span" title="City not matched in geography.xml">
        {city}*
      </CityText>
    ) : (
      <CityText as="span">{city}</CityText>
    )
  },
}

export const LIST_REGION_COLUMN = {
  key: 'region_abbreviation',
  header: 'State/Prov',
  title: 'State, province, or national region',
  render: (row) => (
    <AbbrCell value={row.region_abbreviation} title={row.region_name || row.region_abbreviation || undefined} />
  ),
}

export const LIST_COUNTRY_COLUMN = {
  key: 'country',
  header: 'Country',
  sortAccessor: (row) => row.country_abbreviation || row.country || '',
  render: (row) => (
    <AbbrCell
      value={row.country_abbreviation || row.country}
      title={row.country && row.country !== row.country_abbreviation ? row.country : undefined}
    />
  ),
}

export const LIST_LOCATION_COLUMN = {
  key: 'location',
  header: 'Location',
  render: (row) => <CityText as="span">{formatListLocation(row)}</CityText>,
}

/**
 * Team mark cell for list tables — city under the name (SIM-450).
 */
export function ListTeamCell({ row }) {
  const city = row.is_national ? null : row.city
  return (
    <div className="min-w-0">
      <TeamMark
        team={row}
        size="xs"
        showName
        link
        labelClassName="font-semibold"
      />
      {city ? (
        <CityText as="div" className="text-xs font-normal" title={city}>
          {row.city_geography_match === false ? `${city}*` : city}
        </CityText>
      ) : null}
    </div>
  )
}

export const LIST_TEAM_COLUMN = {
  key: 'team',
  header: 'Team',
  render: (row) => <ListTeamCell row={row} />,
}

/**
 * Linked league name cell for list tables.
 */
export function ListLeagueCell({ row }) {
  if (!row.league_id) {
    return row.is_national ? 'National' : 'Independent'
  }
  return (
    <Link to={`/leagues/${row.league_id}`} className="text-slate-200 hover:text-white">
      {row.league_abbreviation ? `${row.league_abbreviation} · ${row.league_name}` : row.league_name}
    </Link>
  )
}

export const LIST_LEAGUE_COLUMN = {
  key: 'league',
  header: 'League',
  render: (row) => <ListLeagueCell row={row} />,
}