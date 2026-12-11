/*
 * Player List filters. Uses the live directory endpoints (pro, amateurs, free agents).
 * Hall of Fame ids come from /api/hof. Retired-number ids come from club profiles.
 */

export const PLAYER_POSITIONS = ['C', '1B', '2B', '3B', 'SS', 'LF', 'CF', 'RF', 'DH', 'SP', 'RP', 'CL']

export const PLAYER_STATUSES = [
  { value: 'pro', label: 'Pro' },
  { value: 'amateur', label: 'Amateur' },
  { value: 'free_agent', label: 'Free agent' },
  { value: 'retired', label: 'Retired' },
]

export function emptyPlayerFilters() {
  return {
    status: 'pro',
    nationId: '',
    position: '',
    minAge: '',
    maxAge: '',
    hof: '',
    retiredNumber: '',
  }
}

export function filtersFromSearch(params) {
  const status = params.get('status') || 'pro'
  return {
    status: PLAYER_STATUSES.some((item) => item.value === status) ? status : 'pro',
    nationId: params.get('nation_id') || '',
    position: params.get('position') || '',
    minAge: params.get('min_age') || '',
    maxAge: params.get('max_age') || '',
    hof: params.get('hof') || '',
    retiredNumber: params.get('retired_number') || '',
  }
}

export function searchFromFilters(filters) {
  const params = new URLSearchParams()
  if (filters.status && filters.status !== 'pro') params.set('status', filters.status)
  if (filters.nationId) params.set('nation_id', filters.nationId)
  if (filters.position) params.set('position', filters.position)
  if (filters.minAge !== '') params.set('min_age', filters.minAge)
  if (filters.maxAge !== '') params.set('max_age', filters.maxAge)
  if (filters.hof) params.set('hof', filters.hof)
  if (filters.retiredNumber) params.set('retired_number', filters.retiredNumber)
  return params
}

/**
 * Directory URL for the selected status. Age range and honor filters stay on the client.
 */
export function playerListPath(filters) {
  const params = new URLSearchParams()
  if (filters.status === 'amateur') {
    params.set('limit', '500')
    if (filters.nationId) params.set('nation_id', filters.nationId)
    if (filters.position) params.set('position', filters.position)
    if (filters.minAge !== '' && filters.minAge === filters.maxAge) params.set('age', filters.minAge)
    return `/api/players/amateurs?${params.toString()}`
  }
  if (filters.status === 'free_agent') {
    params.set('limit', '500')
    if (filters.nationId) params.set('nation_id', filters.nationId)
    if (filters.position) params.set('position', filters.position)
    return `/api/players/free-agents?${params.toString()}`
  }
  params.set('limit', '500')
  params.set('stat', 'ops_plus')
  if (filters.position) params.set('position', filters.position)
  return `/api/players?${params.toString()}`
}

export function rowsFromPlayerPayload(data) {
  if (Array.isArray(data)) return data
  if (Array.isArray(data?.players)) return data.players
  return []
}

export function normalizeDirectoryRow(row) {
  const nationName = row.nation_name || row.nationality || row.birth_nation || null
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

export function retiredNumberNeedsLoad(filters) {
  return filters?.retiredNumber === 'yes' || filters?.retiredNumber === 'no'
}

/**
 * Keep rows that match the Player List filters. Honor sets are optional until loaded.
 */
export function applyPlayerDirectoryFilters(rows, filters, { hofIds = null, retiredIds = null } = {}) {
  return (rows || []).filter((row) => {
    if (filters.status === 'retired') {
      const retired = row.player_status === 'retired' || row.is_active === false || row.retired_season != null
      if (!retired) return false
    } else if (filters.status === 'pro') {
      if (row.player_status && row.player_status !== 'pro') return false
    } else if (row.player_status && row.player_status !== filters.status) {
      return false
    }
    if (filters.nationId && String(row.nation_id || '') !== String(filters.nationId)) return false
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
