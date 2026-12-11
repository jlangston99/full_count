/*
 * FILE GUIDE — teamCreate.js
 * What this is: Validation and country default for the short Add Team form.
 * What the user sees: Required identity and placement fields; country only when
 * the league region is not a single country.
 * API endpoints: None. CreateTeam.jsx posts /api/teams.
 */

function cleanText(value) {
  return String(value || '').trim()
}

/**
 * Country stored on the club when the league region is exactly one country.
 * Returns null when the commissioner must type a country.
 */
export function defaultCountryForLeagueRegion(regionName, { regions = [], customRegions = [] } = {}) {
  const name = cleanText(regionName)
  if (!name) return null

  const catalog = (regions || []).find((row) => row?.name === name)
  if (catalog?.kind === 'country') return catalog.name

  const custom = (customRegions || []).find((row) => row?.name === name)
  const nations = []
  for (const raw of custom?.nation_names || []) {
    const nation = cleanText(raw)
    if (nation && !nations.includes(nation)) nations.push(nation)
  }
  if (nations.length === 1) return nations[0]
  return null
}

/**
 * Client-side required-field check. countryRequired is false when the league
 * region already supplies a single country.
 */
export function validateCreateTeamForm(form, { countryRequired = false } = {}) {
  if (!cleanText(form?.name) || !cleanText(form?.nick_name) || !cleanText(form?.abbreviation) || !cleanText(form?.city)) {
    return 'Name, nickname, abbreviation, and city are required.'
  }
  if (!cleanText(form?.league_id) || !cleanText(form?.division_id)) {
    return 'League and division are required.'
  }
  if (countryRequired && !cleanText(form?.country)) {
    return 'Country is required for this league.'
  }
  return null
}

export function buildCreateTeamPayload(form, fixedCountry) {
  const payload = {
    name: cleanText(form.name),
    nick_name: cleanText(form.nick_name),
    abbreviation: cleanText(form.abbreviation),
    city: cleanText(form.city),
    league_id: Number(form.league_id),
    division_id: Number(form.division_id),
  }
  const country = cleanText(fixedCountry) || cleanText(form.country)
  if (country) payload.country = country
  return payload
}

/**
 * Prefill the short Add Team form from an existing club (cloneFrom).
 */
export function formFromTeamClone(data = {}) {
  return {
    name: data?.name || '',
    nick_name: data?.nick_name || '',
    abbreviation: data?.abbreviation || '',
    city: data?.city || '',
    country: data?.country || '',
    league_id: data?.league_id != null && data.league_id !== '' ? String(data.league_id) : '',
    division_id: data?.division_id != null && data.division_id !== '' ? String(data.division_id) : '',
  }
}

/**
 * League-page Add team opens the short form with this league fixed.
 */
export function leagueLockedCreatePath(leagueId) {
  const params = new URLSearchParams({
    league_id: String(leagueId),
    lock_league: '1',
  })
  return `/teams/new?${params.toString()}`
}

/**
 * League id when Add team was opened from that league's page.
 * Empty when the form is the open directory create.
 */
export function lockedLeagueIdFromSearch(searchParams) {
  if (String(searchParams?.get?.('lock_league') || '') !== '1') return ''
  const id = cleanText(searchParams.get('league_id'))
  return /^\d+$/.test(id) ? id : ''
}

/**
 * Where a locked create returns so the new club shows on that league page.
 */
export function leaguePageAfterCreate(lockedLeagueId) {
  const id = cleanText(lockedLeagueId)
  return /^\d+$/.test(id) ? `/leagues/${id}` : null
}
