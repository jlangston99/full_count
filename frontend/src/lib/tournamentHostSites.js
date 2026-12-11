import { optionalInteger } from './tournamentAuthoring.js'

export const EMPTY_HOST_SITE = {
  nation_id: '',
  ballpark_id: '',
  stage_scope: '',
  stage_number: '',
}

const ADVANCE_DEFAULT_ABBRS = new Set(['WC', 'WBC'])

export function defaultHostRecurrence(abbreviation) {
  const abbr = String(abbreviation || '').trim().toUpperCase()
  return ADVANCE_DEFAULT_ABBRS.has(abbr) ? 'advance' : 'clear'
}

function stageFieldsFromSite(site) {
  const scope = String(site?.stage_scope || '').toLowerCase()
  if (scope === 'all') {
    return { stage_scope: 'all', stage_number: '' }
  }
  if (site?.stage_number != null && site.stage_number !== '') {
    return { stage_scope: 'stage', stage_number: String(site.stage_number) }
  }
  return { stage_scope: '', stage_number: '' }
}

export function normalizeHostSites(hostSites) {
  if (!Array.isArray(hostSites)) {
    return []
  }
  return hostSites
    .map((site) => ({
      nation_id: site?.nation_id != null ? String(site.nation_id) : '',
      ballpark_id: site?.ballpark_id != null ? String(site.ballpark_id) : '',
      ...stageFieldsFromSite(site),
    }))
    .filter((site) => site.nation_id || site.ballpark_id)
}

/** Persisted host-site payload — omits blank draft rows and untagged stage keys. */
export function serializeHostSites(rows) {
  return rows
    .map((row) => {
      const site = {
        nation_id: optionalInteger(row.nation_id),
        ballpark_id: optionalInteger(row.ballpark_id),
      }
      if (row.stage_scope === 'all') {
        site.stage_scope = 'all'
      } else if (row.stage_scope === 'stage') {
        const stageNumber = optionalInteger(row.stage_number)
        if (stageNumber != null) {
          site.stage_number = stageNumber
          site.stage_scope = 'stage'
        }
      }
      return site
    })
    .filter((row) => row.nation_id != null || row.ballpark_id != null)
}

export function hostSitesPropKey(hostSites) {
  return JSON.stringify(serializeHostSites(normalizeHostSites(hostSites)))
}
