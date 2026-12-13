/*
 * Player List filters. Directory rows come from GET /api/players/directory.
 * Stored names are one string: first token is the first name, the rest is last name.
 */

export const PLAYER_POSITIONS = ['C', '1B', '2B', '3B', 'SS', 'LF', 'CF', 'RF', 'DH', 'SP', 'RP', 'CL']

export const PLAYER_STATUSES = [
  { value: 'pro', label: 'Pro' },
  { value: 'amateur', label: 'Amateur' },
  { value: 'free_agent', label: 'Free agent' },
  { value: 'retired', label: 'Retired' },
]

export const DIRECTORY_PAGE_SIZE = 250

/** Wait this long after the last search keystroke before writing q/location to the URL. */
export const PLAYER_SEARCH_DEBOUNCE_MS = 250

/**
 * Full-page loading only on the first directory fetch. Later query-path changes
 * keep the Player List filter bar mounted so search inputs keep focus.
 */
export function playerListShowsFullPageLoading({ loading, hasData, hasLoadedOnce }) {
  if (hasLoadedOnce) return false
  return Boolean(loading && !hasData)
}

export function emptyPlayerFilters() {
  return {
    all: false,
    roster: true,
    retired: false,
    q: '',
    location: '',
    nationId: '',
    nationIdB: '',
    position: '',
    minAge: '',
    maxAge: '',
    hof: '',
    retiredNumber: '',
    page: 1,
  }
}

function truthyFlag(value, fallback) {
  if (value == null || value === '') return fallback
  const text = String(value).toLowerCase()
  if (text === '1' || text === 'true' || text === 'yes' || text === 'on') return true
  if (text === '0' || text === 'false' || text === 'no' || text === 'off') return false
  return fallback
}

export function filtersFromSearch(params) {
  const legacy = params.get('status')
  let all = truthyFlag(params.get('all'), false)
  let roster = truthyFlag(params.get('roster'), true)
  let retired = truthyFlag(params.get('retired'), false)
  if (legacy === 'retired') {
    roster = false
    retired = true
  } else if (legacy === 'free_agent') {
    roster = false
    retired = false
  } else if (legacy === 'amateur') {
    all = true
  } else if (legacy === 'pro') {
    roster = true
    retired = false
  }
  const page = Number(params.get('page') || 1)
  return {
    all,
    roster,
    retired,
    q: params.get('q') || '',
    location: params.get('location') || '',
    nationId: params.get('nation_id') || '',
    nationIdB: params.get('nation_id_b') || '',
    position: params.get('position') || '',
    minAge: params.get('min_age') || '',
    maxAge: params.get('max_age') || '',
    hof: params.get('hof') || '',
    retiredNumber: params.get('retired_number') || '',
    page: Number.isFinite(page) && page > 0 ? Math.trunc(page) : 1,
  }
}

export function searchFromFilters(filters) {
  const params = new URLSearchParams()
  if (filters.all) params.set('all', '1')
  if (!filters.roster) params.set('roster', '0')
  if (filters.retired) params.set('retired', '1')
  if (filters.q) params.set('q', filters.q)
  if (filters.location) params.set('location', filters.location)
  if (filters.nationId) params.set('nation_id', filters.nationId)
  if (filters.nationIdB) params.set('nation_id_b', filters.nationIdB)
  if (filters.position) params.set('position', filters.position)
  if (filters.minAge !== '') params.set('min_age', filters.minAge)
  if (filters.maxAge !== '') params.set('max_age', filters.maxAge)
  if (filters.hof) params.set('hof', filters.hof)
  if (filters.retiredNumber) params.set('retired_number', filters.retiredNumber)
  if (filters.page && filters.page > 1) params.set('page', String(filters.page))
  return params
}

export function directoryPool(filters) {
  if (filters?.all) return 'all'
  if (filters?.roster && filters?.retired) return 'union'
  if (filters?.roster) return 'roster'
  if (filters?.retired) return 'retired'
  return 'free_agent'
}

/**
 * Directory URL for the current Player List filters. The API applies pool,
 * name, location, nation, position, age, and honor filters.
 */
export function playerListPath(filters) {
  const params = new URLSearchParams()
  params.set('limit', String(DIRECTORY_PAGE_SIZE))
  const page = filters.page && filters.page > 0 ? filters.page : 1
  params.set('offset', String((page - 1) * DIRECTORY_PAGE_SIZE))
  if (filters.all) {
    params.set('all', 'true')
  } else {
    params.set('on_roster', filters.roster ? 'true' : 'false')
    params.set('retired', filters.retired ? 'true' : 'false')
  }
  if (filters.q) params.set('q', filters.q)
  if (filters.location) params.set('location', filters.location)
  if (filters.nationId) params.set('nation_id', filters.nationId)
  if (filters.nationIdB) params.set('nation_id_b', filters.nationIdB)
  if (filters.position) params.set('position', filters.position)
  if (filters.minAge !== '') params.set('min_age', filters.minAge)
  if (filters.maxAge !== '') params.set('max_age', filters.maxAge)
  if (filters.hof) params.set('hof', filters.hof)
  if (filters.retiredNumber) params.set('retired_number', filters.retiredNumber)
  return `/api/players/directory?${params.toString()}`
}

export function rowsFromPlayerPayload(data) {
  if (Array.isArray(data)) return data
  if (Array.isArray(data?.players)) return data.players
  return []
}

export function directoryTotal(data, fallback = 0) {
  if (data && Number.isFinite(Number(data.total))) return Number(data.total)
  return fallback
}

export function normalizeDirectoryRow(row) {
  const nationName = row.nationality || row.nation_name || row.birth_nation || null
  return {
    ...row,
    player_status: row.player_status || 'pro',
    nationality: nationName,
    country: row.country || nationName,
    country_abbreviation: row.country_abbreviation || row.nationality_abbreviation || null,
    season_stats: row.season_stats || null,
  }
}

export function hofIdSet(payload) {
  const ids = new Set()
  for (const row of payload?.inductees || []) {
    if (row?.player_id != null) ids.add(row.player_id)
  }
  return ids
}

export function retiredNumberNeedsLoad() {
  return false
}

export function splitPlayerName(name) {
  const parts = String(name || '')
    .trim()
    .split(/\s+/)
    .filter(Boolean)
  return {
    first: parts[0] || '',
    last: parts.slice(1).join(' '),
  }
}

export function nameMatchesQuery(name, query) {
  const needle = String(query || '')
    .trim()
    .toLowerCase()
  if (!needle) return true
  const full = String(name || '')
    .trim()
    .toLowerCase()
  if (needle.includes(' ')) return full.includes(needle)
  const { first, last } = splitPlayerName(name)
  return first.toLowerCase().includes(needle) || last.toLowerCase().includes(needle)
}

function locationHaystack(row) {
  return [
    row.birth_city,
    row.birth_state,
    row.birthplace,
    row.city,
    row.region_name,
    row.region_abbreviation,
    row.country,
    row.nationality,
    row.nation_name,
    row.birth_nation,
    row.secondary_nationality,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()
}

export function locationMatchesQuery(row, query) {
  const needle = String(query || '')
    .trim()
    .toLowerCase()
  if (!needle) return true
  return locationHaystack(row).includes(needle)
}

export function nationMatchesFilters(row, nationId, nationIdB) {
  const primary = row?.nation_id == null ? '' : String(row.nation_id)
  const secondary = row?.secondary_nation_id == null ? '' : String(row.secondary_nation_id)
  if (nationId && nationIdB) {
    const holds = new Set([primary, secondary].filter(Boolean))
    return holds.has(String(nationId)) && holds.has(String(nationIdB))
  }
  if (nationId) {
    return primary === String(nationId) || secondary === String(nationId)
  }
  return true
}

export function rowInDirectoryPool(row, filters) {
  const pool = directoryPool(filters)
  const status = row.player_status || 'pro'
  const rostered = row.team_id != null && status === 'pro' && row.is_active !== false
  const retired = status === 'retired' || (row.is_active === false && status !== 'amateur' && status !== 'free_agent')
  if (pool === 'all') return true
  if (pool === 'roster') return rostered
  if (pool === 'retired') return retired
  if (pool === 'union') return rostered || retired
  return status === 'free_agent'
}

/**
 * Keep rows that match the Player List filters. Used by tests and as a
 * defensive client pass; the directory API already applies the same rules.
 */
export function applyPlayerDirectoryFilters(rows, filters, { hofIds = null, retiredIds = null } = {}) {
  return (rows || []).filter((row) => {
    if (!rowInDirectoryPool(row, filters)) return false
    if (!nameMatchesQuery(row.name, filters.q)) return false
    if (!locationMatchesQuery(row, filters.location)) return false
    if (!nationMatchesFilters(row, filters.nationId, filters.nationIdB)) return false
    if (filters.position && String(row.position || '') !== filters.position) return false
    const age = Number(row.age)
    if (filters.minAge !== '' && (!Number.isFinite(age) || age < Number(filters.minAge))) return false
    if (filters.maxAge !== '' && (!Number.isFinite(age) || age > Number(filters.maxAge))) return false
    if (filters.hof === 'yes' && !(hofIds && hofIds.has(row.id))) return false
    if (filters.hof === 'no' && hofIds && hofIds.has(row.id)) return false
    if (filters.retiredNumber === 'yes' && !(retiredIds && retiredIds.has(row.id))) return false
    if (filters.retiredNumber === 'no' && retiredIds && retiredIds.has(row.id)) return false
    return true
  })
}

let retiredIdsPromise = null

/**
 * Player ids that have a retired uniform number. Loaded from club profiles, once per session.
 */
export function loadRetiredNumberPlayerIds(fetchJson) {
  if (!retiredIdsPromise) {
    retiredIdsPromise = (async () => {
      const teams = await fetchJson('/api/teams/picker')
      const clubs = (teams || []).filter((team) => team?.league_id && !team.is_national)
      const ids = new Set()
      const queue = [...clubs]
      async function worker() {
        while (queue.length) {
          const team = queue.shift()
          const profile = await fetchJson(`/api/teams/${team.id}/profile`)
          for (const item of profile?.retired_numbers?.items || []) {
            if (item?.player_id != null) ids.add(item.player_id)
          }
        }
      }
      await Promise.all(Array.from({ length: 4 }, () => worker()))
      return ids
    })().catch((error) => {
      retiredIdsPromise = null
      throw error
    })
  }
  return retiredIdsPromise
}
