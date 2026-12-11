/*
 * FILE GUIDE — leagueAuthoring.js
 * What this is: Shared helpers for Create League and Edit League authoring forms.
 * What the user sees: (none directly — powers section panels and payloads).
 * API endpoints: Shapes for POST /api/leagues and future PATCH expansions.
 */

import { formatBestOfSelectLabel, formatFirstToWins } from './format.js'
import { buildRelegationRulesPayload } from './relegationRulesPayload.js'
import { LEAGUE_REGION_ORDER } from './nations.js'
import { rulePackFormFields, rulePackToApi } from './rulePack.js'

export const HARDCODED_LEAGUE_TYPE = 'Club'
export const FALLBACK_REGIONS = [...LEAGUE_REGION_ORDER, 'World']

export const CREATE_LEAGUE_SECTIONS = [
  { id: 'league-basic', label: 'Basic Info' },
  { id: 'league-structure', label: 'Structure' },
  { id: 'league-schedule', label: 'Schedule' },
  { id: 'league-playoffs', label: 'Playoffs' },
  { id: 'league-relegation', label: 'Promo / Rel' },
  { id: 'league-teams', label: 'Teams' },
  { id: 'league-import', label: 'CSV Import' },
]

export const EDIT_LEAGUE_SECTIONS = [
  { id: 'league-basic', label: 'Basic Info' },
  { id: 'league-structure', label: 'Structure' },
  { id: 'league-schedule', label: 'Schedule' },
  { id: 'league-playoffs', label: 'Playoffs' },
  { id: 'league-relegation', label: 'Promo / Rel' },
  { id: 'league-teams', label: 'Teams' },
]

export const scheduleTypeOptions = [
  { value: 'total_games', label: 'Single total-games target' },
  { value: 'by_opponent_class', label: 'By opponent class' },
]

export const OPPONENT_CLASS_COUNT_DEFAULTS = {
  games_vs_division: '12',
  games_vs_same_subleague: '6',
  games_vs_other_subleague: '3',
}

export const playoffModeOptions = [
  { value: 'top_n', label: 'Top N from league standings' },
  { value: 'division_winners_wildcards', label: 'Division winners + wildcards' },
]

export const divisionStandingsBasisOptions = [
  { value: 'overall', label: 'Overall regular-season record (default)' },
  { value: 'division_games', label: 'Division games only (SEC / MLS model)' },
]

/** League playoff seed placement after invites are chosen (orthogonal to avoid-divisional). */
export const playoffSeedingOrderOptions = [
  {
    value: 'winners_first',
    label: 'Division / subleague winners above wildcards (default)',
  },
  {
    value: 'league_standing',
    label: 'By league standing (wildcards may rank above winners)',
  },
]

export const topNOptions = [
  { value: '2', label: 'Top 2' },
  { value: '4', label: 'Top 4' },
  { value: '8', label: 'Top 8' },
]

export const seriesLengthOptions = ['1', '3', '5', '7'].map((value) => ({
  value,
  // Keep “Best of 1 …” (not stage’s “1 — single game”) so playoff/relegation selects stay consistent.
  label:
    value === '1'
      ? `Best of 1 ${formatFirstToWins(1, { paren: true })}`
      : formatBestOfSelectLabel(value),
}))

export function nextId(prefix) {
  return `${prefix}-${Math.random().toString(36).slice(2, 10)}`
}

export function cleanText(value) {
  const trimmed = value?.trim()
  return trimmed ? trimmed : undefined
}

export function optionalInteger(value) {
  if (value === '' || value === null || value === undefined) {
    return undefined
  }

  const parsed = Number.parseInt(String(value), 10)
  return Number.isNaN(parsed) ? undefined : parsed
}

export function createDivision(name = '') {
  return { id: nextId('division'), name }
}

export function createSubleague(name = '') {
  return {
    id: nextId('subleague'),
    name,
    divisions: [createDivision('')],
  }
}

export function createTeam(placement = { subleague: '', division: '' }) {
  return {
    id: nextId('team'),
    name: '',
    nick_name: '',
    abbreviation: '',
    country: '',
    city: '',
    subleague: placement.subleague,
    division: placement.division,
    logo_path: '',
    color_primary: '',
    color_secondary: '',
  }
}

export function defaultBasicState() {
  return {
    name: '',
    abbreviation: '',
    region: '',
    level: '1',
    logo_path: '',
    color_primary: '',
    color_secondary: '',
    ...rulePackFormFields(null),
    prestige: '5',
  }
}

export function defaultScheduleState() {
  return {
    config_type: 'total_games',
    total_games: '162',
    games_vs_division: '',
    games_vs_same_subleague: '',
    games_vs_other_subleague: '',
  }
}

/** Apply a single schedule field edit; seeds opponent-class counts when switching modes. */
export function applyScheduleUpdate(schedule, field, value) {
  if (field === 'config_type' && value === 'by_opponent_class' && schedule.config_type !== 'by_opponent_class') {
    const next = { ...schedule, config_type: value }
    for (const [key, defaultValue] of Object.entries(OPPONENT_CLASS_COUNT_DEFAULTS)) {
      if (next[key] === '' || next[key] == null) {
        next[key] = defaultValue
      }
    }
    return next
  }

  return { ...schedule, [field]: value }
}

export function defaultPlayoffsState() {
  return {
    enabled: false,
    mode: 'top_n',
    top_n: '4',
    wildcard_spots: '2',
    series_length: '7',
    divisional_matchups: 'off',
    seeding_order: 'winners_first',
    division_standings_basis: 'overall',
    tiebreakers: null,
    gac_berth_enabled: false,
    gac_berth_spots: '1',
  }
}

export function hasStartedTeam(team) {
  return [
    team.name,
    team.nick_name,
    team.abbreviation,
    team.country,
    team.city,
    team.logo_path,
    team.color_primary,
    team.color_secondary,
  ].some((value) => cleanText(value))
}

export function isCompleteTeam(team) {
  return cleanText(team.name) && cleanText(team.nick_name) && cleanText(team.abbreviation) && cleanText(team.country)
}

export function blankStructureFallback(leagueAbbreviation) {
  return cleanText(leagueAbbreviation) || ''
}

export function normalizeStructure(subleagues, leagueAbbreviation = '') {
  const fallback = blankStructureFallback(leagueAbbreviation)
  const singleSubleague = subleagues.length === 1
  const normalized = subleagues.map((subleague, subleagueIndex) => {
    const singleDivision = (subleague.divisions || []).length === 1
    const divisions =
      (subleague.divisions || []).map((division, divisionIndex) => ({
        name:
          cleanText(division.name) ||
          (singleDivision ? fallback : `Division ${divisionIndex + 1}`),
      })) || []

    return {
      name:
        cleanText(subleague.name) ||
        (singleSubleague ? fallback : `Subleague ${subleagueIndex + 1}`),
      divisions: divisions.length ? divisions : [{ name: fallback }],
    }
  })

  return normalized.length ? normalized : [{ name: fallback, divisions: [{ name: fallback }] }]
}

export function countDivisions(structure) {
  return structure.reduce((total, subleague) => total + subleague.divisions.length, 0)
}

export function countSubleagues(structure) {
  return Array.isArray(structure) ? structure.length : 0
}

/** Even wildcard split (R1). Remainder (R2) goes to the earliest subleagues. */
export function splitWildcardSpots(wildcardSpots, subleagueCount) {
  const spots = Math.max(0, Number(wildcardSpots) || 0)
  const count = Math.max(0, Number(subleagueCount) || 0)
  if (count <= 0) {
    return []
  }
  if (count === 1) {
    return [spots]
  }
  const base = Math.floor(spots / count)
  const remainder = spots % count
  return Array.from({ length: count }, (_, index) => base + (index < remainder ? 1 : 0))
}

/** True when 2/4 subleagues can run equal independent pods until Final 2/4. */
export function leaguePlayoffUsesSubleaguePods(subleagueCount, fieldSize) {
  if (![2, 4].includes(subleagueCount)) {
    return false
  }
  if (!fieldSize || fieldSize < 2 || fieldSize % subleagueCount !== 0) {
    return false
  }
  const perPod = fieldSize / subleagueCount
  return perPod >= 2 && (perPod & (perPod - 1)) === 0
}

export function defaultPlayoffMode(structure) {
  return countDivisions(structure) > 1 ? 'division_winners_wildcards' : 'top_n'
}

export function suggestedWildcardSpots(divisionCount, targetSize = 4) {
  if (divisionCount <= 0) {
    return 0
  }
  const size = targetSize >= divisionCount ? targetSize : divisionCount <= 4 ? 4 : 8
  return Math.max(0, size - divisionCount)
}

export function getDefaultPlacement(structure) {
  const firstSubleague = structure[0] || { name: '', divisions: [{ name: '' }] }
  const firstDivision = firstSubleague.divisions[0] || { name: '' }
  return { subleague: firstSubleague.name, division: firstDivision.name }
}

export function resolvePlacement(team, structure) {
  const defaultPlacement = getDefaultPlacement(structure)
  const matchingSubleague = structure.find((subleague) => subleague.name === team.subleague)
  if (!matchingSubleague) {
    return defaultPlacement
  }

  const matchingDivision = matchingSubleague.divisions.find((division) => division.name === team.division)
  return {
    subleague: matchingSubleague.name,
    division: matchingDivision?.name || matchingSubleague.divisions[0]?.name || defaultPlacement.division,
  }
}

export function buildGacBerthPayload(playoffs) {
  return {
    enabled: Boolean(playoffs?.gac_berth_enabled),
    spots: optionalInteger(playoffs?.gac_berth_spots) ?? 1,
  }
}

export function buildPlayoffPayload(playoffs) {
  if (!playoffs?.enabled) {
    return undefined
  }

  const payload = {
    enabled: true,
    mode: playoffs.mode || 'top_n',
    series_length: optionalInteger(playoffs.series_length) ?? 7,
    avoid_divisional_matchups: playoffs.divisional_matchups === 'avoid',
    encourage_divisional_matchups: playoffs.divisional_matchups === 'encourage',
    seeding_order: playoffs.seeding_order === 'league_standing' ? 'league_standing' : 'winners_first',
    gac_berth: buildGacBerthPayload(playoffs),
  }

  if (payload.mode === 'top_n') {
    payload.top_n = optionalInteger(playoffs.top_n) ?? 4
  } else {
    payload.wildcard_spots = optionalInteger(playoffs.wildcard_spots) ?? 0
    payload.division_standings_basis =
      playoffs.division_standings_basis === 'division_games' ? 'division_games' : 'overall'
  }

  const tiebreakers = Array.isArray(playoffs.tiebreakers) && playoffs.tiebreakers.length
    ? playoffs.tiebreakers.filter((id) => typeof id === 'string')
    : null
  if (tiebreakers?.length) {
    payload.tiebreakers = tiebreakers
  }

  return payload
}

export function buildLeaguePayload({ basic, schedule, subleagues, teams, playoffs, relegationRules, leagues }) {
  const structure = normalizeStructure(subleagues, basic.abbreviation)
  const playoffCore = buildPlayoffPayload(playoffs)
  const gacBerth = buildGacBerthPayload(playoffs)
  const playoff = playoffCore
    ? playoffCore
    : gacBerth.enabled
      ? { enabled: false, gac_berth: gacBerth }
      : undefined
  const relegation_rules = buildRelegationRulesPayload(relegationRules, { leagues, structure })

  return {
    name: cleanText(basic.name),
    abbreviation: cleanText(basic.abbreviation),
    region: cleanText(basic.region),
    type: cleanText(basic.type) || HARDCODED_LEAGUE_TYPE,
    level: cleanText(basic.level),
    logo_path: cleanText(basic.logo_path),
    color_primary: cleanText(basic.color_primary),
    color_secondary: cleanText(basic.color_secondary),
    ...rulePackToApi(basic),
    schedule: {
      config_type: schedule.config_type,
      total_games: optionalInteger(schedule.total_games),
      games_vs_division: optionalInteger(schedule.games_vs_division),
      games_vs_same_subleague: optionalInteger(schedule.games_vs_same_subleague),
      games_vs_other_subleague: optionalInteger(schedule.games_vs_other_subleague),
    },
    subleagues: structure.map((subleague) => ({
      name: subleague.name,
      divisions: subleague.divisions.map((division) => ({ name: division.name })),
    })),
    teams: teams
      .filter(hasStartedTeam)
      .map((team) => {
        const placement = resolvePlacement(team, structure)
        return {
          name: cleanText(team.name),
          nick_name: cleanText(team.nick_name),
          abbreviation: cleanText(team.abbreviation),
          country: cleanText(team.country),
          city: cleanText(team.city),
          subleague: placement.subleague,
          division: placement.division,
          logo_path: cleanText(team.logo_path),
          color_primary: cleanText(team.color_primary),
          color_secondary: cleanText(team.color_secondary),
        }
      }),
    ...(playoff ? { playoff } : {}),
    ...(relegation_rules.length ? { relegation_rules } : {}),
    ...(optionalInteger(basic.max_teams_per_division) != null
      ? { max_teams_per_division: optionalInteger(basic.max_teams_per_division) }
      : {}),
  }
}

/** Metadata + relegation PATCH body; optionally include playoff (offseason-only on server). */
export function buildLeagueMetadataPatch({ basic, relegationRules, leagues, structure, playoffs = null }) {
  const prestige = optionalInteger(basic.prestige)
  const payload = {
    name: cleanText(basic.name),
    abbreviation: cleanText(basic.abbreviation),
    region: cleanText(basic.region),
    level: optionalInteger(basic.level),
    prestige: prestige ?? undefined,
    ...rulePackToApi(basic),
    logo_path: cleanText(basic.logo_path),
    color_primary: cleanText(basic.color_primary),
    color_secondary: cleanText(basic.color_secondary),
    relegation_rules: buildRelegationRulesPayload(relegationRules, { leagues, structure }),
  }

  if (playoffs != null) {
    const gacBerth = buildGacBerthPayload(playoffs)
    payload.playoff = playoffs.enabled
      ? { ...buildPlayoffPayload(playoffs), gac_berth: gacBerth }
      : { enabled: false, gac_berth: gacBerth }
  }

  return payload
}

/** Create-parity schedule object for PATCH /api/leagues/:id (offseason-only on the server). */
export function buildSchedulePatch(schedule) {
  if (schedule.config_type === 'by_opponent_class') {
    return {
      config_type: 'by_opponent_class',
      // Optional max: blank → exact class counts; set → mins + ratio fill (SIM-418).
      total_games: optionalInteger(schedule.total_games),
      games_vs_division: optionalInteger(schedule.games_vs_division),
      games_vs_same_subleague: optionalInteger(schedule.games_vs_same_subleague),
      games_vs_other_subleague: optionalInteger(schedule.games_vs_other_subleague),
    }
  }
  return {
    config_type: 'total_games',
    total_games: optionalInteger(schedule.total_games),
  }
}

export function validateSchedule(schedule) {
  if (schedule.config_type === 'total_games' && !optionalInteger(schedule.total_games)) {
    return 'Set a total game count or switch the schedule mode.'
  }

  if (
    schedule.config_type === 'by_opponent_class' &&
    (optionalInteger(schedule.games_vs_division) == null ||
      optionalInteger(schedule.games_vs_same_subleague) == null ||
      optionalInteger(schedule.games_vs_other_subleague) == null)
  ) {
    return 'Fill in the division, same-subleague, and other-subleague game counts for the opponent-class schedule.'
  }

  return null
}

/** Edit League PATCH: metadata + Promo/Rel, optionally schedule/structure/placement/playoffs when unlocked. */
export function buildLeagueEditPatch({
  basic,
  relegationRules,
  leagues,
  structure,
  schedule,
  includeSchedule,
  subleagues,
  teams,
  includeStructure,
  playoffs = null,
  includePlayoffs = false,
}) {
  const payload = buildLeagueMetadataPatch({
    basic,
    relegationRules,
    leagues,
    structure,
    playoffs: includePlayoffs ? playoffs : null,
  })
  if (includeSchedule && schedule) {
    payload.schedule = buildSchedulePatch(schedule)
  }
  if (includeStructure) {
    Object.assign(
      payload,
      buildStructureAndPlacementPatch({
        subleagues: subleagues || [],
        teams: teams || [],
        leagueAbbreviation: basic?.abbreviation,
      }),
    )
  }
  return payload
}

/** Structure + team placement PATCH body (offseason-only on the server). */
export function buildStructureAndPlacementPatch({ subleagues, teams, leagueAbbreviation }) {
  const fallback = blankStructureFallback(leagueAbbreviation)
  const singleSubleague = (subleagues || []).length === 1
  const structureRows = (subleagues || []).map((subleague, subleagueIndex) => {
    const divisions = subleague.divisions || []
    const singleDivision = divisions.length === 1
    return {
      ...(subleague.persistedId != null ? { id: subleague.persistedId } : {}),
      name: cleanText(subleague.name) || (singleSubleague ? fallback : `Subleague ${subleagueIndex + 1}`),
      divisions: divisions.map((division, divisionIndex) => ({
        ...(division.persistedId != null ? { id: division.persistedId } : {}),
        name: cleanText(division.name) || (singleDivision ? fallback : `Division ${divisionIndex + 1}`),
      })),
    }
  })

  const normalized = normalizeStructure(subleagues || [], leagueAbbreviation)
  const teamRows = (teams || [])
    .filter(hasStartedTeam)
    .map((team) => {
      const placement = resolvePlacement(team, normalized)
      const row = {
        subleague: placement.subleague,
        division: placement.division,
        name: cleanText(team.name),
        nick_name: cleanText(team.nick_name),
        abbreviation: cleanText(team.abbreviation),
        country: cleanText(team.country),
        city: cleanText(team.city),
        logo_path: cleanText(team.logo_path),
        color_primary: cleanText(team.color_primary),
        color_secondary: cleanText(team.color_secondary),
      }
      if (team.persistedId != null) {
        row.id = team.persistedId
      }
      return row
    })

  return {
    subleagues: structureRows.length
      ? structureRows
      : [{ name: fallback, divisions: [{ name: fallback }] }],
    teams: teamRows,
  }
}

export function validateStructureNames(subleagues) {
  if (subleagues.length > 1 && subleagues.some((subleague) => !cleanText(subleague.name))) {
    return 'Name every subleague when you have more than one (a lone subleague can stay blank — it uses the league abbreviation).'
  }

  for (const subleague of subleagues) {
    if (subleague.divisions.length > 1 && subleague.divisions.some((division) => !cleanText(division.name))) {
      return 'Name every division when a subleague has more than one (a lone division can stay blank — it uses the league abbreviation).'
    }
  }

  return null
}

export function validatePlayoffs(playoffs, structure) {
  if (!playoffs?.enabled) {
    return null
  }

  const seriesLength = optionalInteger(playoffs.series_length)
  if (![1, 3, 5, 7].includes(seriesLength)) {
    return 'Choose a playoff series length (best of 1, 3, 5, or 7).'
  }

  if (playoffs.mode === 'top_n') {
    const topN = optionalInteger(playoffs.top_n)
    if (![2, 4, 8].includes(topN)) {
      return 'Top-N playoffs need 2, 4, or 8 teams.'
    }
    return null
  }

  if (playoffs.mode === 'division_winners_wildcards') {
    const divisionTotal = countDivisions(structure)
    const subleagueTotal = countSubleagues(structure)
    const wildcards = optionalInteger(playoffs.wildcard_spots) ?? 0
    if (wildcards < 0) {
      return 'Wildcard spots cannot be negative.'
    }
    const fieldSize = divisionTotal + wildcards
    if (![2, 4, 8].includes(fieldSize)) {
      return `Division winners (${divisionTotal}) + wildcards (${wildcards}) must total 2, 4, or 8 teams for a single-elim bracket.`
    }
    // Non-divisible wildcards use R2 (uneven by 1) — preview in UI, do not block save.
    if (leaguePlayoffUsesSubleaguePods(subleagueTotal, fieldSize)) {
      const normalized = normalizeStructure(structure, 'LG')
      const splits = splitWildcardSpots(wildcards, subleagueTotal)
      const perSub = normalized.map((subleague, index) => subleague.divisions.length + (splits[index] || 0))
      const expected = fieldSize / subleagueTotal
      if (perSub.some((count) => count !== expected)) {
        return (
          `With ${subleagueTotal} subleagues, each subleague needs ${expected} playoff teams ` +
          `(division winners + its wildcards) so pods stay even until Final ${subleagueTotal}.`
        )
      }
    }
    return null
  }

  return 'Pick how teams advance into the playoffs.'
}

export function validateLeagueForm({ basic, schedule, subleagues, teams, playoffs }) {
  if (!cleanText(basic.name) || !cleanText(basic.abbreviation) || !cleanText(basic.region)) {
    return 'Complete the league name, abbreviation, and region before saving.'
  }

  const structureError = validateStructureNames(subleagues)
  if (structureError) {
    return structureError
  }

  if (schedule.config_type === 'total_games' && !optionalInteger(schedule.total_games)) {
    return 'Set a total game count or switch the schedule mode.'
  }

  if (
    schedule.config_type === 'by_opponent_class' &&
    (optionalInteger(schedule.games_vs_division) == null ||
      optionalInteger(schedule.games_vs_same_subleague) == null ||
      optionalInteger(schedule.games_vs_other_subleague) == null)
  ) {
    return 'Fill in the division, same-subleague, and other-subleague game counts for the opponent-class schedule.'
  }

  const playoffError = validatePlayoffs(playoffs, normalizeStructure(subleagues))
  if (playoffError) {
    return playoffError
  }

  const enteredTeams = teams.filter(hasStartedTeam)
  if (!enteredTeams.length) {
    return 'Add at least one team in the Teams section or use the CSV import flow instead.'
  }

  if (enteredTeams.some((team) => !isCompleteTeam(team))) {
    return 'Each started team row needs a name, nickname, abbreviation, and country.'
  }

  return null
}

export function validateBasicMetadata(basic) {
  if (!cleanText(basic.name) || !cleanText(basic.abbreviation) || !cleanText(basic.region)) {
    return 'Complete the league name, abbreviation, and region before saving.'
  }
  const prestige = optionalInteger(basic.prestige)
  if (prestige != null && (prestige < 1 || prestige > 10)) {
    return 'Prestige must be between 1 and 10.'
  }
  return null
}

export function regionOptionsFromApi(rows) {
  const fromApiRegions = []
  const fromApiCustoms = []
  const fromApiCountries = []
  const catalogLoaded = Array.isArray(rows)
  for (const row of rows || []) {
    const name = row?.name
    if (!name) continue
    if (row.kind === 'country') {
      fromApiCountries.push(name)
    } else if (row.kind === 'custom_region') {
      fromApiCustoms.push(name)
    } else {
      fromApiRegions.push(name)
    }
  }
  // SIM-496: when the API returned a (possibly filtered) catalog, trust it.
  // Only use FALLBACK_REGIONS when no rows payload was provided at all.
  const mapRegions = catalogLoaded
    ? fromApiRegions
    : [...FALLBACK_REGIONS]
  return {
    mapRegionOptions: mapRegions.length || catalogLoaded ? mapRegions : FALLBACK_REGIONS,
    customRegionOptions: fromApiCustoms,
    countryOptions: fromApiCountries,
  }
}

export function basicFromLeague(data) {
  return {
    name: data?.name || '',
    abbreviation: data?.abbreviation || '',
    region: data?.region || '',
    level: data?.level != null ? String(data.level) : '',
    logo_path: data?.logo_path || '',
    color_primary: data?.color_primary || '',
    color_secondary: data?.color_secondary || '',
    ...rulePackFormFields(data),
    prestige: data?.prestige != null ? String(data.prestige) : '5',
  }
}

export function scheduleFromLeague(data) {
  const config = data?.schedule_config || {}
  return {
    config_type: config.config_type || 'total_games',
    total_games: config.total_games != null ? String(config.total_games) : '',
    games_vs_division: config.games_vs_division != null ? String(config.games_vs_division) : '',
    games_vs_same_subleague: config.games_vs_same_subleague != null ? String(config.games_vs_same_subleague) : '',
    games_vs_other_subleague: config.games_vs_other_subleague != null ? String(config.games_vs_other_subleague) : '',
  }
}

/** Hydrate Playoffs section from GET /api/leagues/:id `playoff` summary. */
export function playoffsFromLeague(data) {
  const playoff = data?.playoff
  const gac = playoff?.gac_berth || {}
  const gacFields = {
    gac_berth_enabled: Boolean(gac.enabled),
    gac_berth_spots: gac.spots != null ? String(gac.spots) : '1',
  }
  if (!playoff?.enabled) {
    return { ...defaultPlayoffsState(), ...gacFields }
  }

  return {
    enabled: true,
    mode: playoff.mode === 'division_winners_wildcards' ? 'division_winners_wildcards' : 'top_n',
    top_n: playoff.top_n != null ? String(playoff.top_n) : '4',
    wildcard_spots: playoff.wildcard_spots != null ? String(playoff.wildcard_spots) : '2',
    series_length: playoff.series_length != null ? String(playoff.series_length) : '7',
    divisional_matchups: playoff.avoid_divisional_matchups
      ? 'avoid'
      : playoff.encourage_divisional_matchups
        ? 'encourage'
        : 'off',
    seeding_order: playoff.seeding_order === 'league_standing' ? 'league_standing' : 'winners_first',
    division_standings_basis:
      playoff.division_standings_basis === 'division_games' ? 'division_games' : 'overall',
    tiebreakers: Array.isArray(playoff.tiebreakers) && playoff.tiebreakers.length ? playoff.tiebreakers : null,
    ...gacFields,
  }
}

export function subleaguesFromDivisionsApi(divisionsData) {
  const subleagues = divisionsData?.subleagues || []
  const divisions = divisionsData?.divisions || []
  if (!subleagues.length && !divisions.length) {
    return [createSubleague('')]
  }

  const bySubId = new Map()
  for (const sub of subleagues) {
    bySubId.set(sub.id, {
      id: `subleague-${sub.id}`,
      name: sub.name || '',
      divisions: [],
    })
  }

  for (const division of divisions) {
    const subId = division.subleague_id
    let bucket = bySubId.get(subId)
    if (!bucket) {
      bucket = {
        id: `subleague-${subId || nextId('sub')}`,
        name: division.subleague_name || '',
        divisions: [],
      }
      bySubId.set(subId ?? bucket.id, bucket)
    }
    bucket.divisions.push({
      id: `division-${division.id}`,
      name: division.name || '',
    })
  }

  const result = [...bySubId.values()].map((sub) =>
    sub.divisions.length ? sub : { ...sub, divisions: [createDivision('')] },
  )
  return result.length ? result : [createSubleague('')]
}

export function teamsFromLeague(teams, structure) {
  const rows = teams || []
  if (!rows.length) {
    return [createTeam(getDefaultPlacement(structure))]
  }

  const divisionMetaById = new Map()
  const subleagueNameById = new Map()
  for (const sub of structure || []) {
    if (sub.persistedId != null) {
      subleagueNameById.set(sub.persistedId, sub.name)
    }
    for (const division of sub.divisions || []) {
      if (division.persistedId != null) {
        divisionMetaById.set(division.persistedId, { name: division.name, subleague: sub.name })
      }
    }
  }

  return rows.map((team) => {
    const divisionMeta = divisionMetaById.get(team.division_id)
    const placement = resolvePlacement(
      {
        subleague:
          team.subleague_name ||
          subleagueNameById.get(team.subleague_id) ||
          divisionMeta?.subleague ||
          '',
        division: team.division_name || divisionMeta?.name || '',
      },
      structure,
    )
    return {
      id: `team-${team.id}`,
      persistedId: team.id,
      name: team.name || '',
      nick_name: team.nick_name || '',
      abbreviation: team.abbreviation || '',
      country: team.country || '',
      city: team.city || '',
      subleague: placement.subleague,
      division: placement.division,
      logo_path: team.logo_path || '',
      color_primary: team.color_primary || '',
      color_secondary: team.color_secondary || '',
    }
  })
}

/** Attach persisted ids onto authoring subleagues for placement resolution. */
export function subleaguesFromDivisionsApiWithIds(divisionsData) {
  const subleagues = divisionsData?.subleagues || []
  const divisions = divisionsData?.divisions || []
  if (!subleagues.length && !divisions.length) {
    return [createSubleague('')]
  }

  const bySubId = new Map()
  for (const sub of subleagues) {
    bySubId.set(sub.id, {
      id: `subleague-${sub.id}`,
      persistedId: sub.id,
      name: sub.name || '',
      divisions: [],
    })
  }

  for (const division of divisions) {
    const subId = division.subleague_id
    let bucket = bySubId.get(subId)
    if (!bucket) {
      bucket = {
        id: `subleague-${subId || nextId('sub')}`,
        persistedId: subId,
        name: division.subleague_name || '',
        divisions: [],
      }
      bySubId.set(subId ?? bucket.id, bucket)
    }
    bucket.divisions.push({
      id: `division-${division.id}`,
      persistedId: division.id,
      name: division.name || '',
    })
  }

  const result = [...bySubId.values()].map((sub) =>
    sub.divisions.length ? sub : { ...sub, divisions: [createDivision('')] },
  )
  return result.length ? result : [createSubleague('')]
}

export function scheduleFromCloneTemplate(schedule = {}) {
  return scheduleFromLeague({ schedule_config: schedule })
}

export function subleaguesFromCloneTemplate(subleagues = []) {
  if (!subleagues.length) {
    return [createSubleague('')]
  }
  return subleagues.map((subleague) => ({
    id: nextId('subleague'),
    name: subleague.name || '',
    divisions: (subleague.divisions?.length ? subleague.divisions : [{ name: '' }]).map((division) => ({
      id: nextId('division'),
      name: division.name || '',
    })),
  }))
}

export function teamsFromCloneTemplate(teams = []) {
  if (!teams.length) {
    return [createTeam()]
  }
  return teams.map((team) => ({
    ...createTeam({ subleague: team.subleague || '', division: team.division || '' }),
    name: team.name || '',
    nick_name: team.nick_name || '',
    abbreviation: team.abbreviation || '',
    country: team.country || '',
    city: team.city || '',
    logo_path: team.logo_path || '',
    color_primary: team.color_primary || '',
    color_secondary: team.color_secondary || '',
  }))
}

export function relegationRulesFromCloneTemplate(rules = []) {
  return (rules || []).map((rule) => ({
    id: nextId('relegation'),
    rule_type: rule.rule_type || 'bottom_n',
    spots: String(rule.spots ?? 1),
    league_scope: rule.league_scope !== false,
    from_subleague: rule.from_subleague || '',
    from_division: rule.from_division || '',
    to_league_id: rule.to_league_id ? String(rule.to_league_id) : '',
    to_league_name: rule.to_league_name || '',
    to_subleague: rule.to_subleague || 'Main',
    to_division: rule.to_division || 'Main',
    include_wildcard: Boolean(rule.include_wildcard),
    wildcard_spots: String(rule.wildcard_spots ?? 1),
    create_tournament: Boolean(rule.create_tournament),
    tournament_id: rule.tournament_id ? String(rule.tournament_id) : '',
    series_length: String(rule.series_length ?? 5),
    tournament_name: rule.tournament_name || '',
    start_season: rule.start_season != null ? String(rule.start_season) : '',
    create_reciprocal: false,
  }))
}

/** Map a GET /api/leagues/:id/clone-template body into Create League form state. */
export function formFromLeagueCloneTemplate(template = {}) {
  return {
    basic: {
      ...basicFromLeague(template),
      type: template.type || HARDCODED_LEAGUE_TYPE,
      max_teams_per_division:
        template.max_teams_per_division != null ? String(template.max_teams_per_division) : '',
    },
    schedule: scheduleFromCloneTemplate(template.schedule || {}),
    subleagues: subleaguesFromCloneTemplate(template.subleagues || []),
    teams: teamsFromCloneTemplate(template.teams || []),
    playoffs: playoffsFromLeague({ playoff: template.playoff }),
    relegationRules: relegationRulesFromCloneTemplate(template.relegation_rules || []),
  }
}

export function placementOptionsFromStructure(structure) {
  return structure.map((subleague) => ({
    subleague: subleague.name,
    divisions: subleague.divisions.map((division) => division.name),
  }))
}

export function playoffFieldSize(playoffs, divisionTotal) {
  if (!playoffs?.enabled) {
    return 0
  }
  if (playoffs.mode === 'top_n') {
    return optionalInteger(playoffs.top_n) ?? 0
  }
  return divisionTotal + (optionalInteger(playoffs.wildcard_spots) ?? 0)
}
