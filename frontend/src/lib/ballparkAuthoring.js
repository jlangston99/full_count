/*
 * FILE GUIDE — ballparkAuthoring.js
 * What this is: Form state and payload builders for commissioner ballpark create/edit.
 */

export const FACTOR_ROWS = [
  { key: 'hr', label: 'HR' },
  { key: 'double', label: '2B' },
  { key: 'triple', label: '3B' },
  { key: 'single', label: '1B' },
  { key: 'contact', label: 'Contact' },
]

export const FENCE_ROWS = [
  { key: 'lf_pole', label: 'LF pole' },
  { key: 'lf', label: 'LF' },
  { key: 'lcf_gap', label: 'LCF gap' },
  { key: 'cf', label: 'CF' },
  { key: 'rcf_gap', label: 'RCF gap' },
  { key: 'rf', label: 'RF' },
  { key: 'rf_pole', label: 'RF pole' },
]

export const DEFAULT_FENCE_DISTANCES = {
  lf_pole: '330',
  lf: '330',
  lcf_gap: '375',
  cf: '400',
  rcf_gap: '375',
  rf: '330',
  rf_pole: '330',
}

export const DEFAULT_FENCE_HEIGHTS = {
  lf_pole_height: '8',
  lf_height: '8',
  lcf_gap_height: '8',
  cf_height: '8',
  rcf_gap_height: '8',
  rf_height: '8',
  rf_pole_height: '8',
}

export function defaultFactorForm() {
  const factors = {}
  for (const row of FACTOR_ROWS) {
    factors[row.key] = '100'
    factors[`${row.key}_lhb`] = '100'
    factors[`${row.key}_rhb`] = '100'
  }
  return factors
}

export function defaultBallparkForm() {
  return {
    name: '',
    city: '',
    country: '',
    altitude_ft: '0',
    capacity: '',
    logo_path: '',
    authoring_mode: 'factors',
    park_factors: defaultFactorForm(),
    fence_distances_ft: { ...DEFAULT_FENCE_DISTANCES },
    fence_heights_ft: { ...DEFAULT_FENCE_HEIGHTS },
    team_ids: [],
    tournament_ids: [],
  }
}

export function ballparkFormFromApi(data) {
  const factors = defaultFactorForm()
  const source = data?.park_factors || {}
  for (const row of FACTOR_ROWS) {
    factors[row.key] = String(source[row.key] ?? 100)
    factors[`${row.key}_lhb`] = String(source[`${row.key}_lhb`] ?? source[row.key] ?? 100)
    factors[`${row.key}_rhb`] = String(source[`${row.key}_rhb`] ?? source[row.key] ?? 100)
  }
  const fences = { ...DEFAULT_FENCE_DISTANCES }
  const fenceSource = data?.fence_distances_ft || {}
  for (const row of FENCE_ROWS) {
    fences[row.key] = String(fenceSource[row.key] ?? DEFAULT_FENCE_DISTANCES[row.key])
  }
  return {
    name: data?.name || '',
    city: data?.city || '',
    country: data?.country || '',
    altitude_ft: String(data?.altitude_ft ?? 0),
    capacity: data?.capacity == null || data?.capacity === '' ? '' : String(data.capacity),
    logo_path: data?.logo_path || '',
    authoring_mode: 'factors',
    park_factors: factors,
    fence_distances_ft: fences,
    fence_heights_ft: { ...DEFAULT_FENCE_HEIGHTS },
    team_ids: data?.team_ids || [],
    tournament_ids: data?.tournament_ids || [],
  }
}

/** Prefill create from an existing park; leave tenants empty so clone does not steal clubs. */
export function ballparkFormFromClone(data) {
  return {
    ...ballparkFormFromApi(data),
    team_ids: [],
    tournament_ids: [],
  }
}

function cleanText(value) {
  const trimmed = String(value ?? '').trim()
  return trimmed || undefined
}

function optionalInteger(value) {
  if (value === '' || value == null) return undefined
  const parsed = Number.parseInt(String(value), 10)
  return Number.isFinite(parsed) ? parsed : undefined
}

export function validateBallparkForm(form) {
  if (!cleanText(form.name)) return 'Ballpark name is required.'
  if (!cleanText(form.city)) return 'City is required.'
  if (!cleanText(form.country)) return 'Country is required.'
  return null
}

export function buildBallparkPayload(form) {
  const park_factors = {}
  for (const row of FACTOR_ROWS) {
    park_factors[row.key] = optionalInteger(form.park_factors?.[row.key]) ?? 100
    park_factors[`${row.key}_lhb`] = optionalInteger(form.park_factors?.[`${row.key}_lhb`]) ?? park_factors[row.key]
    park_factors[`${row.key}_rhb`] = optionalInteger(form.park_factors?.[`${row.key}_rhb`]) ?? park_factors[row.key]
  }
  const fence_distances_ft = {}
  for (const row of FENCE_ROWS) {
    fence_distances_ft[row.key] = optionalInteger(form.fence_distances_ft?.[row.key]) ?? Number(DEFAULT_FENCE_DISTANCES[row.key])
  }
  const fence_heights_ft = {}
  for (const row of FENCE_ROWS) {
    fence_heights_ft[`${row.key}_height`] = optionalInteger(form.fence_heights_ft?.[`${row.key}_height`]) ?? 8
  }
  return {
    name: cleanText(form.name),
    city: cleanText(form.city),
    country: cleanText(form.country),
    altitude_ft: optionalInteger(form.altitude_ft) ?? 0,
    capacity: optionalInteger(form.capacity) ?? null,
    logo_path: cleanText(form.logo_path) ?? null,
    authoring_mode: form.authoring_mode || 'factors',
    park_factors,
    fence_distances_ft,
    fence_heights_ft,
    team_ids: (form.team_ids || []).map((id) => Number(id)).filter((id) => Number.isFinite(id)),
    tournament_ids: (form.tournament_ids || []).map((id) => Number(id)).filter((id) => Number.isFinite(id)),
  }
}
