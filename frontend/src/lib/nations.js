/*
 * FILE GUIDE — nations.js
 * What this is: Helpers to group, filter, and sort national teams by region and Elo rank.
 * What the user sees: Nations rankings with an optional region filter.
 * API endpoints: None; transforms /api/nations, /api/teams, and region catalog data
 */

// --- Section: Constants ---
export const LEAGUE_REGION_ORDER = [
  'Pacific',
  'Eastern Asia',
  'Europe',
  'Africa',
  'Western Asia',
  'Anglo America',
  'Central America & Caribbean',
  'South America',
]

/**
 * Display label for a league region, defaulting to Other.
 */
export function formatLeagueRegionLabel(leagueRegion) {
  return leagueRegion || 'Other'
}

/**
 * Sort index for geographic region ordering.
 */
function leagueRegionSortIndex(leagueRegion) {
  const index = LEAGUE_REGION_ORDER.indexOf(leagueRegion)
  return index === -1 ? LEAGUE_REGION_ORDER.length : index
}

/**
 * Compare region names using the create-league / world-map order.
 */
export function compareLeagueRegionNames(left, right) {
  if (!left) return 1
  if (!right) return -1
  const leftIndex = leagueRegionSortIndex(left)
  const rightIndex = leagueRegionSortIndex(right)
  if (leftIndex !== rightIndex) {
    return leftIndex - rightIndex
  }
  return left.localeCompare(right)
}

/**
 * Build region filter options for Nations rankings.
 *
 * Prefers editable catalog rows from GET /api/regions/custom (OG 8 + user-defined),
 * then fills any missing world-map names from GET /api/regions (kind: region).
 * Skips World — the "All regions" filter already shows everyone.
 */
export function buildNationRankingRegionOptions(customRegions, catalogRegions) {
  const options = []
  const seen = new Set()
  const catalogLoaded = Array.isArray(catalogRegions)
  const activationConfigured = (customRegions || []).some(
    (region) => region?.activation_configured === true,
  )

  for (const region of customRegions || []) {
    const name = region?.name
    if (!name || name === 'World' || seen.has(name)) continue
    // SIM-496: when this save configured activation, skip inactive templates.
    if (activationConfigured && region?.active === false) continue
    seen.add(name)
    options.push({
      name,
      nationNames: Array.isArray(region.nation_names) ? region.nation_names : null,
    })
  }

  for (const row of catalogRegions || []) {
    if (row?.kind && row.kind !== 'region' && row.kind !== 'custom_region') continue
    const name = row?.name
    if (!name || name === 'World' || seen.has(name)) continue
    seen.add(name)
    options.push({ name, nationNames: null })
  }

  // Only fill OG defaults when no catalog was loaded (offline / empty bootstrap).
  // When the API returned a filtered play catalog, trust it (including scrubbed empty).
  if (!catalogLoaded) {
    for (const name of LEAGUE_REGION_ORDER) {
      if (seen.has(name)) continue
      seen.add(name)
      options.push({ name, nationNames: null })
    }
  }

  return options.sort((left, right) => compareLeagueRegionNames(left.name, right.name))
}

/**
 * Filter nations to a selected ranking region.
 *
 * Uses custom-region membership when available; otherwise matches league_region.
 * Empty regionName returns all nations (global list).
 */
export function filterNationsByRankingRegion(nations, regionName, regionOptions = []) {
  if (!regionName) {
    return nations || []
  }
  const option = (regionOptions || []).find((row) => row.name === regionName)
  const membership = option?.nationNames
  if (Array.isArray(membership) && membership.length > 0) {
    const allowed = new Set(membership)
    return (nations || []).filter((nation) => allowed.has(nation.name))
  }
  return (nations || []).filter((nation) => (nation.league_region || '') === regionName)
}

/**
 * Group nation rows by league_region (e.g. national entrants pickers).
 */
export function groupNationsByLeagueRegion(nations) {
  const groups = new Map()
  for (const nation of nations) {
    const key = nation.league_region || ''
    if (!groups.has(key)) {
      groups.set(key, [])
    }
    groups.get(key).push(nation)
  }

  const keys = [...groups.keys()].sort(compareLeagueRegionNames)

  return keys.map((leagueRegion) => ({
    leagueRegion,
    nations: groups.get(leagueRegion),
  }))
}

/**
 * Merge nation metadata with matching national team records.
 */
export function enrichNationsWithTeams(nations, nationalTeams) {
  const teamByName = Object.fromEntries(
    (nationalTeams || []).map((team) => [team.name || team.country, team]),
  )

  return (nations || []).map((nation) => {
    const team = teamByName[nation.name]
    return {
      ...nation,
      team_id: nation.team_id ?? team?.id ?? null,
      // Prefer career intl W-L from /api/nations; picker Team.wins is often stale/zero.
      wins: nation.wins ?? team?.wins ?? 0,
      losses: nation.losses ?? team?.losses ?? 0,
      logo_path: nation.logo_path || team?.logo_path,
      logo_paths: nation.logo_paths || team?.logo_paths,
      color_primary: team?.color_primary,
      color_secondary: team?.color_secondary,
      standings_bar: team?.standings_bar ?? null,
    }
  })
}

/**
 * Sort nations by elo_rank ascending, then name.
 */
export function sortNationsByEloRank(nations) {
  return [...(nations || [])].sort((left, right) => {
    const leftRank = left.elo_rank ?? Number.MAX_SAFE_INTEGER
    const rightRank = right.elo_rank ?? Number.MAX_SAFE_INTEGER
    if (leftRank !== rightRank) {
      return leftRank - rightRank
    }
    return (left.name || '').localeCompare(right.name || '')
  })
}

/**
 * Assign 1-2-2-4 competition ranks over items sorted by value descending.
 * Mirrors backend `_competition_rankings` in nation_ratings.py.
 */
export function assignCompetitionRanks(items, getValue) {
  const list = items || []
  const ordered = list.map((item, index) => ({
    index,
    value: getValue(item),
    name: item?.name || '',
  }))
  ordered.sort((left, right) => {
    if (right.value !== left.value) {
      return right.value - left.value
    }
    return left.name.localeCompare(right.name)
  })

  const ranksByIndex = new Array(list.length)
  let lastValue
  let rank = 0
  ordered.forEach((entry, position) => {
    if (position === 0 || entry.value !== lastValue) {
      rank = position + 1
      lastValue = entry.value
    }
    ranksByIndex[entry.index] = rank
  })
  return ranksByIndex
}

/**
 * Attach within-filter Region Rank + Region Legacy Rank (competition style).
 */
export function withRegionCompetitionRanks(nations) {
  const list = nations || []
  const eloRanks = assignCompetitionRanks(list, (nation) => Number(nation.elo_rating ?? 0))
  const legacyRanks = assignCompetitionRanks(list, (nation) => Number(nation.legacy_points ?? 0))
  return list.map((nation, index) => ({
    ...nation,
    region_rank: eloRanks[index],
    region_legacy_rank: legacyRanks[index],
  }))
}

/**
 * Sort nations by region_rank ascending, then name.
 */
export function sortNationsByRegionRank(nations) {
  return [...(nations || [])].sort((left, right) => {
    const leftRank = left.region_rank ?? Number.MAX_SAFE_INTEGER
    const rightRank = right.region_rank ?? Number.MAX_SAFE_INTEGER
    if (leftRank !== rightRank) {
      return leftRank - rightRank
    }
    return (left.name || '').localeCompare(right.name || '')
  })
}
