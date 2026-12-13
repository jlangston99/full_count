/*
 * FILE GUIDE — faPreferenceCopy.js
 * What this is: Plain-language free-agency preference copy for the player page (SIM-515).
 * What the user sees: Exact deal preferences plus weight percentages as ranking shares.
 * API endpoints: None (reads fa_preferences already on GET /api/players/:id).
 */

import { formatContractMoney } from './format.js'

export const FA_WEIGHT_KEYS = ['hometown', 'money', 'years', 'aav', 'league_prestige', 'culture']

export const FA_WEIGHT_LABELS = {
  hometown: 'Hometown',
  money: 'Total money',
  years: 'Contract length',
  aav: 'AAV',
  league_prestige: 'League prestige',
  culture: 'Culture',
}

export const FA_WEIGHT_TIPS = {
  hometown: 'Share of the ranking that comes from hometown club, nation, or region. It is not a yes/no hometown demand.',
  money: 'Share of the ranking that comes from total guaranteed dollars.',
  years: 'Share of the ranking that comes from contract length. The exact year range is listed under Exact preferences.',
  aav: 'Share of the ranking that comes from AAV (average annual value).',
  league_prestige: 'Share of the ranking that comes from league prestige.',
  culture: 'Culture relates to overall win% and trophy count. Higher win% and more trophies rank better.',
}

function mappedWeights(prefs) {
  const weights = prefs?.weights && typeof prefs.weights === 'object' ? { ...prefs.weights } : {}
  if (weights.culture == null && weights.location != null) {
    weights.culture = weights.location
  }
  return weights
}

function nosObject(value) {
  return value && typeof value === 'object' ? value : {}
}

function yearLabel(value) {
  const n = Number(value)
  return `${n} year${n === 1 ? '' : 's'}`
}

function yearRange(minValue, maxValue) {
  if (minValue == null && maxValue == null) return null
  if (minValue != null && maxValue != null) {
    if (Number(minValue) === Number(maxValue)) return yearLabel(minValue)
    return `${minValue}–${maxValue} years`
  }
  if (minValue != null) return `at least ${yearLabel(minValue)}`
  return `at most ${yearLabel(maxValue)}`
}

function moneyRange(minValue, maxValue) {
  if (minValue == null && maxValue == null) return null
  if (minValue != null && maxValue != null) {
    return `${formatContractMoney(minValue)}–${formatContractMoney(maxValue)}`
  }
  if (minValue != null) return `at least ${formatContractMoney(minValue)}`
  return `at most ${formatContractMoney(maxValue)}`
}

export function faWeightLabel(key) {
  return FA_WEIGHT_LABELS[key] || String(key || '').replace(/_/g, ' ')
}

export function faWeightRows(prefs) {
  const weights = mappedWeights(prefs)
  return FA_WEIGHT_KEYS.map((key) => ({
    key,
    label: faWeightLabel(key),
    value: Number(weights[key]),
  }))
    .filter((row) => Number.isFinite(row.value))
    .sort((a, b) => b.value - a.value || a.key.localeCompare(b.key))
}

function yearsPreference(hard, soft) {
  const hardRange = yearRange(hard.min_years, hard.max_years)
  const softRange = yearRange(soft.min_years, soft.max_years)
  if (hardRange) {
    return `Contract length: will not sign unless the deal is ${hardRange}.`
  }
  if (softRange) {
    const outside =
      soft.max_years != null
        ? ` A ${Number(soft.max_years) + 1}-year offer sits outside that range and scores worse.`
        : ''
    return `Contract length: prefers ${softRange}.${outside}`
  }
  return 'Contract length: no stated year range. Ranking treats 3-year deals as the best fit.'
}

function aavPreference(hard, soft) {
  const hardRange = moneyRange(hard.min_aav, hard.max_aav)
  const softRange = moneyRange(soft.min_aav, soft.max_aav)
  if (hardRange) return `AAV: will not sign unless AAV is ${hardRange}.`
  if (softRange) return `AAV: prefers AAV ${softRange}. Missing that range lowers the offer.`
  return 'AAV: no stated AAV floor or cap. Higher AAV still ranks better.'
}

function moneyPreference(hard, soft) {
  const hardRange = moneyRange(hard.min_total, hard.max_total)
  const softRange = moneyRange(soft.min_total, soft.max_total)
  if (hardRange) return `Total money: will not sign unless total money is ${hardRange}.`
  if (softRange) return `Total money: prefers total money ${softRange}. Missing that range lowers the offer.`
  return 'Total money: no stated total-money floor or cap. Higher totals still rank better.'
}

function prestigePreference(hard, soft) {
  if (hard.min_prestige != null) {
    return `League prestige: will not sign with a league below prestige ${hard.min_prestige}.`
  }
  if (soft.min_prestige != null) {
    return `League prestige: loses interest below prestige ${soft.min_prestige}. Higher prestige still ranks better.`
  }
  return 'League prestige: no prestige floor. Higher league prestige ranks better.'
}

function hometownPreference(hard, soft, prefs) {
  if (hard.hometown_team) return 'Hometown: will not sign with the hometown team.'
  if (hard.hometown_nation) return 'Hometown: will not sign with a club in the hometown nation.'
  if (hard.home_region) return 'Hometown: will not sign with a club in the home region.'
  if (soft.hometown_team) return 'Hometown: less interested in the hometown team.'
  if (soft.hometown_nation) return 'Hometown: less interested in clubs in the hometown nation.'
  if (soft.home_region) return 'Hometown: less interested in clubs in the home region.'
  const preferredTeams = Array.isArray(prefs?.preferred_team_ids) ? prefs.preferred_team_ids : []
  if (preferredTeams.length) {
    return `Hometown: ranks hometown clubs first, and also prefers clubs ${preferredTeams.join(', ')}.`
  }
  return 'Hometown: prefers the hometown club, then hometown nation, then home region. No named club veto.'
}

function culturePreference() {
  return 'Culture: ranks clubs by overall win% and trophy count. Higher win% and more trophies rank better.'
}

/** Exact deal preferences in plain terms, independent of the ranking percentages. */
export function exactFaPreferenceLines(prefs) {
  if (!prefs || typeof prefs !== 'object') return []
  const hard = nosObject(prefs.hard_nos)
  const soft = nosObject(prefs.soft_nos)
  return [
    yearsPreference(hard, soft),
    aavPreference(hard, soft),
    moneyPreference(hard, soft),
    prestigePreference(hard, soft),
    hometownPreference(hard, soft, prefs),
    culturePreference(),
  ]
}

export function describeFaPreference(prefs, weightRows) {
  const top = (weightRows || []).slice(0, 2).map((row) => faWeightLabel(row.key))
  const weightText = top.length
    ? `Ranks offers mostly by ${top.join(' and ')}.`
    : 'No weight profile stored.'
  const exact = exactFaPreferenceLines(prefs)
  const yearsLine = exact.find((line) => line.startsWith('Contract length:'))
  return yearsLine ? `${weightText} ${yearsLine}` : weightText
}

export function describeCurrentContract(contract, player) {
  const status = contract?.status || (player?.player_status === 'free_agent' || player?.team_id == null ? 'unsigned' : 'signed')
  if (status === 'unsigned') {
    return {
      headline: 'No current contract',
      detail: 'Unsigned free agent. Club offers on the table are separate from this.',
      teamId: null,
      teamName: null,
    }
  }
  const teamName = contract?.team_name || player?.team?.name || player?.team_name || 'Current club'
  const teamId = contract?.team_id ?? player?.team_id ?? player?.team?.id ?? null
  if (contract?.years != null && contract?.aav != null) {
    const total = contract.total != null ? contract.total : Number(contract.years) * Number(contract.aav)
    return {
      headline: `${contract.years}yr · ${formatContractMoney(contract.aav)} AAV · ${formatContractMoney(total)}`,
      detail: contract.season ? `Signed with ${teamName} in ${contract.season}.` : `Signed with ${teamName}.`,
      teamId,
      teamName,
    }
  }
  return {
    headline: `Under contract with ${teamName}`,
    detail: 'Years, AAV, and total were not stored on this signing.',
    teamId,
    teamName,
  }
}
