/*
 * FILE GUIDE — tournamentAuthoring.js
 * What this is: Tournament form options, validation, and API payload builders.
 * What the user sees: Create/edit tournament wizard fields and stage config.
 * API endpoints: Payloads for POST/PATCH /api/tournaments
 */
import { rulePackFormFields } from './rulePack.js'
import {
  configFieldsFromConfig,
  extractConfigExtra,
  resolveStageConfig,
} from './stageConfigForm.js'

export const teamSourceOptions = [
  { value: 'club', label: 'Club teams (from leagues)' },
  { value: 'national', label: 'National teams (from nations)' },
]


// --- Section: Constants ---
export const tournamentTypeOptions = [
  { value: 'international', label: 'International' },
  { value: 'postseason_i', label: 'Postseason I' },
  { value: 'postseason_ii', label: 'Postseason II' },
  { value: 'gac', label: 'GAC (Global Assembly of Champions)' },
  { value: 'league_cup', label: 'League Cup' },
]

export const phaseOptions = [
  { value: 'intl_phase_i', label: 'International Phase I' },
  { value: 'intl_phase_ii', label: 'International Phase II' },
  { value: 'intl_phase_iii', label: 'International Phase III' },
  { value: 'preseason_phase_i', label: 'Preseason / League Cup I' },
  { value: 'preseason_phase_ii', label: 'Preseason / League Cup II' },
  { value: 'preseason_phase_iii', label: 'Preseason / League Cup III' },
  { value: 'league', label: 'League' },
  { value: 'postseason_i', label: 'Postseason I' },
  { value: 'postseason_ii', label: 'Postseason II' },
  { value: 'gac', label: 'GAC' },
  { value: 'offseason', label: 'Offseason' },
]

export const stageFormatOptions = [
  { value: 'pool_play', label: 'Pool Play' },
  { value: 'swiss_pool_race', label: 'Swiss Race' },
  { value: 'swiss', label: 'Swiss (fixed rounds)' },
  { value: 'single_elim', label: 'Single Elimination' },
  { value: 'double_elim', label: 'Double Elimination' },
  { value: 'triple_elim', label: 'Triple Elimination' },
  { value: 'best_of_series', label: 'Best-of Series' },
]

export const bracketSeedingInitialOptions = [
  { value: 'national_ranking', label: 'National ranking (Elo)' },
  { value: 'club_power', label: 'Club power' },
  { value: 'league_standing', label: 'League standing' },
  { value: 'random', label: 'Random draw' },
  { value: 'pool_rank', label: 'Pool finish' },
  { value: 'split_bracket', label: 'Split winners / losers bracket' },
  { value: 'preserve_entry_seeds', label: 'Preserve existing entry seeds' },
]

export const bracketReseedMetricOptions = [
  { value: 'entry_seed', label: 'Original entry seed' },
  { value: 'national_ranking', label: 'National ranking (Elo)' },
  { value: 'club_power', label: 'Club power' },
  { value: 'league_standing', label: 'League standing' },
  { value: 'pool_finish', label: 'Pool finish rank' },
  { value: 'random', label: 'Random' },
]

export const stageStatusOptions = [
  { value: 'pending', label: 'Pending' },
  { value: 'active', label: 'Active' },
  { value: 'complete', label: 'Complete' },
]

export const advancementQualifierTypes = ['top_n', 'rank_n', 'winner', 'series_winner', 'round_winners', 'race_qualified']

export const downstreamQualifierTypes = [
  'tournament_winner',
  'tournament_runner_up',
  'tournament_top_n',
  'league_champion',
  'league_at_large',
  'league_runner_up',
  'league_top_n',
  'defending_champion',
  'user_assigned',
]

export const TARGET_TOURNAMENT_PENDING = '__pending__'
export const TARGET_TOURNAMENT_SELF = '__self__'
export const BERTH_EDITION_THIS = 'this'
export const BERTH_EDITION_NEXT = 'next'

export const ALL_GROUPS_VALUE = 'ALL GROUPS'

/**
 * Trim string or return undefined if empty.
 */
export function cleanText(value) {
  const trimmed = value?.trim()
  return trimmed ? trimmed : undefined
}

/**
 * True when a group field means every group in the stage.
 */
export function isAllGroupsValue(value) {
  return cleanText(value)?.toUpperCase() === ALL_GROUPS_VALUE
}

/**
 * Parse integer from form input, undefined if blank, null if invalid.
 */
export function optionalInteger(value) {
  if (value === '' || value === null || value === undefined) {
    return undefined
  }
  const parsed = Number.parseInt(String(value), 10)
  return Number.isFinite(parsed) ? parsed : null
}

/**
 * Unique named groups on a stage for advancement selects.
 */
export function stageGroupNameOptions(stage) {
  const seen = new Set()
  return (stage?.groups || [])
    .map((group) => cleanText(group.name))
    .filter((name) => {
      if (!name || seen.has(name)) {
        return false
      }
      seen.add(name)
      return true
    })
}

/**
 * Named groups on the destination stage number (1-based).
 */
export function destinationStageGroupNameOptions(stages, toStageValue) {
  const toStageNumber = optionalInteger(toStageValue)
  if (!toStageNumber) {
    return []
  }
  return stageGroupNameOptions(stages[toStageNumber - 1] ?? { groups: [] })
}

/**
 * True if the user started filling an advancement rule row.
 */
export function hasStartedAdvancementRule(rule) {
  return [rule.from_group, rule.qualifier_type, rule.spots, rule.to_stage, rule.to_group].some((value) =>
    cleanText(value),
  )
}

/**
 * True if the user started filling a downstream berth row.
 */
export function hasStartedQualifierSpot(spot) {
  if (cleanText(spot.qualifier_type) || cleanText(spot.notes) || cleanText(spot.spots)) {
    return true
  }
  if (spot.edition === BERTH_EDITION_NEXT) {
    return true
  }
  const series = cleanText(spot.target_series_key)
  if (series && series !== TARGET_TOURNAMENT_SELF && series !== TARGET_TOURNAMENT_PENDING) {
    return true
  }
  const targetId = spot.target_tournament_id
  if (targetId && targetId !== TARGET_TOURNAMENT_PENDING && targetId !== TARGET_TOURNAMENT_SELF) {
    return true
  }
  return false
}

/**
 * Series identity for a tournament row (abbr preferred).
 */
export function tournamentSeriesKey(tournament) {
  const abbr = cleanText(tournament?.abbreviation)
  if (abbr) {
    return `abbr:${abbr.toLowerCase()}`
  }
  const name = cleanText(tournament?.name)
  return name ? `name:${name.toLowerCase()}` : ''
}

/**
 * Unique series options for This/Next edition berth targeting.
 */
export function tournamentSeriesOptions(tournaments = [], { selfName, selfAbbreviation } = {}) {
  const options = [
    {
      value: TARGET_TOURNAMENT_SELF,
      label: selfName ? `This tournament — ${selfName}` : 'This tournament',
    },
  ]
  const seen = new Set()
  const selfKey = tournamentSeriesKey({ name: selfName, abbreviation: selfAbbreviation })
  if (selfKey) {
    seen.add(selfKey)
  }
  const sorted = [...tournaments].sort((left, right) => String(left.name || '').localeCompare(String(right.name || '')))
  for (const row of sorted) {
    const key = tournamentSeriesKey(row)
    if (!key || seen.has(key)) {
      continue
    }
    seen.add(key)
    options.push({
      value: key,
      label: row.abbreviation ? `${row.name} (${row.abbreviation})` : row.name,
    })
  }
  options.push({ value: TARGET_TOURNAMENT_PENDING, label: 'Tournament to be created' })
  return options
}

/**
 * Summary line for a berth row (this/next edition of series X).
 */
export function berthTargetLabel(spot, seriesOptions = []) {
  const edition = spot.edition === BERTH_EDITION_NEXT ? 'Next edition' : 'This edition'
  const series = cleanText(spot.target_series_key)
  if (series === TARGET_TOURNAMENT_SELF) {
    return `${edition} of this tournament`
  }
  const match = seriesOptions.find((option) => option.value === series)
  if (match && series !== TARGET_TOURNAMENT_PENDING) {
    return `${edition} of ${match.label}`
  }
  if (!series || series === TARGET_TOURNAMENT_PENDING) {
    return spot.edition === BERTH_EDITION_NEXT ? 'Next edition (pending tournament)' : 'Tournament to be created'
  }
  return `${edition} of ${series}`
}

/**
 * Parse JSON config text from an authoring textarea.
 */
export function parseJsonConfig(text) {
  const trimmed = text?.trim()
  if (!trimmed) {
    return {}
  }
  return JSON.parse(trimmed)
}

/**
 * Pretty-print config object for editing, or {} if empty.
 */
export function stringifyConfig(config) {
  if (!config || (typeof config === 'object' && !Object.keys(config).length)) {
    return '{}'
  }
  return JSON.stringify(config, null, 2)
}

/**
 * Initial custom JSON text for club entry when mode is custom; otherwise {}.
 */
export function initialCustomConfigText(entryConfig, mode) {
  if (mode !== 'custom') {
    return '{}'
  }
  return stringifyConfig(entryConfig)
}

/**
 * True for postseason types tied to one league.
 */
export function isSingleLeagueSourcedType(type) {
  const value = cleanText(type)
  return value === 'postseason' || value === 'postseason_i'
}

/**
 * True for the club championship assembled from playoff + table berths.
 */
export function isGacType(type) {
  return cleanText(type) === 'gac'
}

/**
 * True for club postseason tournament types.
 */
export function isLeagueSourcedType(type) {
  const value = cleanText(type)
  return value === 'postseason' || value === 'postseason_i' || value === 'postseason_ii'
}

/**
 * True when Club Entrants may attach multiple leagues (Postseason II, cups).
 * Postseason I stays single-league; GAC/international use berths or national entrants.
 */
export function allowsMultiLeagueClubEntrants(type) {
  const value = cleanText(type)
  if (!value) {
    return false
  }
  if (isSingleLeagueSourcedType(value) || isGacType(value) || value === 'international') {
    return false
  }
  return true
}

/** Seeded Americas league region labels (League.region). */
export const AMERICAS_LEAGUE_REGIONS = new Set([
  'Anglo America',
  'Central America & Caribbean',
  'South America',
])

/**
 * True when a league region is one of the Americas footprints.
 */
export function isAmericasLeagueRegion(region) {
  return AMERICAS_LEAGUE_REGIONS.has(cleanText(region) || '')
}

/**
 * League ids for club standings entry_config: attached list when multi-league, else primary league.
 */
export function clubStandingsLeagueIds({ type, attachedLeagueIds = [], leagueId } = {}) {
  if (allowsMultiLeagueClubEntrants(type)) {
    return attachedLeagueIds.map(optionalInteger).filter(Boolean)
  }
  return [optionalInteger(leagueId)].filter(Boolean)
}

export const TOURNAMENT_HUB_SCOPES = ['playoffs', 'club', 'national']

/**
 * Sidebar hub for a tournament: league playoffs, other club events, or NT events.
 */
export function tournamentHubScope(tournament) {
  if (!tournament) {
    return 'club'
  }
  if (isNationalSourced(tournament) || cleanText(tournament.type) === 'international') {
    return 'national'
  }
  if (isLeagueSourcedType(tournament.type)) {
    return 'playoffs'
  }
  return 'club'
}

export const WBL_FAMILY_KEY = 'wbl'
export const BIG_XII_FAMILY_PATH_KEY = 'bigxii'
export const BIG_XII_FAMILY_HREF = `/tournaments/family/${BIG_XII_FAMILY_PATH_KEY}`
export const BIG_XII_FAMILY_NAME = 'Big XII Tables'
export const BIG_XII_TYPE_LABEL = 'XII'
export const WWF_AGE_BAND = 'u18'
export const WWF_ABBREVIATION = 'WWF'
const WBL_CONFERENCE_COUNT = 13

/**
 * Same-season Big XII ladder neighbors for tournament detail Up/Down (SIM-527).
 * Up = family_tier - 1 (better); Down = family_tier + 1 (worse).
 * `events` are family-hub rows (`tier` + `id`) for one season.
 */
export function familyLadderNeighbors(tournament, events = []) {
  const familyKey = cleanText(tournament?.family_key)?.toLowerCase()
  const tier = Number(tournament?.family_tier)
  if (familyKey !== WBL_FAMILY_KEY || !Number.isFinite(tier) || tier < 1) {
    return { up: null, down: null }
  }
  const byTier = new Map()
  for (const event of events || []) {
    if (event?.id == null) continue
    const eventTier = Number(event.tier ?? event.family_tier)
    if (!Number.isFinite(eventTier) || eventTier < 1) continue
    if (tournament?.season != null && event.season != null && Number(event.season) !== Number(tournament.season)) {
      continue
    }
    byTier.set(eventTier, event)
  }
  return {
    up: byTier.get(tier - 1) || null,
    down: byTier.get(tier + 1) || null,
  }
}

/**
 * Human type label for directory pills (SIM-350: never show raw `wbl` / `U18`).
 */
export function tournamentTypeLabel(tournament) {
  const type = cleanText(tournament?.type)?.toLowerCase()
  if (!type) return '—'
  if (type === 'wbl' || tournament?.family_key === WBL_FAMILY_KEY || tournament?.family_rollup) {
    return BIG_XII_TYPE_LABEL
  }
  if (type === 'gac' || type === 'postseason_ii') return 'GAC'
  if (type === 'postseason_i' || type === 'postseason') return 'Playoffs'
  if (type === 'international') return 'International'
  return type
}

/**
 * Visible abbreviation for lists (XII family rollup, WWF for U18 youth, WBL-*→XII-*).
 */
export function tournamentAbbreviationLabel(tournament) {
  if (tournament?.family_rollup || tournament?.family_key === WBL_FAMILY_KEY) {
    const abbr = cleanText(tournament?.abbreviation)
    if (tournament?.family_rollup) return BIG_XII_TYPE_LABEL
    if (abbr) {
      const upper = abbr.toUpperCase()
      if (upper.startsWith('WBL-')) return `XII-${upper.slice(4)}`
      return abbr
    }
    return BIG_XII_TYPE_LABEL
  }
  const abbr = cleanText(tournament?.abbreviation)
  if (abbr) {
    const upper = abbr.toUpperCase()
    if (upper === 'U18') return WWF_ABBREVIATION
    if (upper.startsWith('WBL-')) return `XII-${upper.slice(4)}`
    return abbr
  }
  if (cleanText(tournament?.age_band)?.toLowerCase() === WWF_AGE_BAND) {
    return WWF_ABBREVIATION
  }
  return '—'
}

/**
 * Age-band pill / filter label. Age bands stay U18/U21; WWF is only the
 * WorldWide Fight tournament abbreviation (SIM-523).
 */
export function tournamentAgeBandLabel(ageBand) {
  const value = cleanText(ageBand)?.toLowerCase()
  if (value === WWF_AGE_BAND) return 'U18'
  if (value === 'u21') return 'U21'
  return value ? value.toUpperCase() : ''
}

/**
 * Roll up conference statuses for the one Big XII directory row.
 * In progress wins; complete only when all 13 conferences are complete.
 */
export function rollupWblStatus(rows) {
  if (rows.some((row) => row.status === 'in_progress')) {
    return 'in_progress'
  }
  if (rows.length === WBL_CONFERENCE_COUNT && rows.every((row) => row.status === 'complete')) {
    return 'complete'
  }
  return 'upcoming'
}

/**
 * Replace each season's Big XII conferences with one family row.
 * Storage still has 13 events; the directory shows one tournament.
 */
export function collapseWblDirectoryRows(rows) {
  const membersBySeason = new Map()
  for (const row of rows) {
    if (row.family_key !== WBL_FAMILY_KEY) continue
    const seasonKey = row.season ?? 'none'
    const members = membersBySeason.get(seasonKey) || []
    members.push(row)
    membersBySeason.set(seasonKey, members)
  }
  if (membersBySeason.size === 0) return rows

  const seenSeasons = new Set()
  const collapsed = []
  for (const row of rows) {
    if (row.family_key !== WBL_FAMILY_KEY) {
      collapsed.push(row)
      continue
    }
    const seasonKey = row.season ?? 'none'
    if (seenSeasons.has(seasonKey)) continue
    seenSeasons.add(seasonKey)
    const members = membersBySeason.get(seasonKey)
    const anchor = members[0]
    const conferenceI = members.find((member) => Number(member.family_tier) === 1)
    collapsed.push({
      ...anchor,
      id: `wbl-family-${seasonKey}`,
      name: BIG_XII_FAMILY_NAME,
      abbreviation: BIG_XII_TYPE_LABEL,
      directory_href: BIG_XII_FAMILY_HREF,
      family_rollup: true,
      status: rollupWblStatus(members),
      total_entrants: members.reduce((sum, member) => sum + (member.total_entrants || member.field_size || 0), 0) || 256,
      champion: conferenceI?.champion ?? null,
      winner_summary: conferenceI?.winner_summary ?? null,
      stage_count: '—',
      age_band: null,
    })
  }
  return collapsed
}

/**
 * Default recurrence for new tournaments by type (Postseason I / GAC = yearly).
 */
export function defaultRecurrenceForType(type) {
  if (isSingleLeagueSourcedType(type) || isGacType(type)) {
    return { is_recurring: true, recurrence_years: '1' }
  }
  return null
}

/**
 * True when tournament uses club teams not national teams.
 */
export function isClubSourced(info) {
  return cleanText(info?.team_source) !== 'national'
}

export const clubEntryModeOptions = [
  { value: 'standings', label: 'From league standings (rules)' },
  { value: 'manual', label: 'Pick specific teams' },
  { value: 'custom', label: 'Custom JSON (advanced)' },
]

/**
 * Infer entry mode (standings/manual/custom) from saved config.
 */
export function clubEntryModeFromConfig(entryConfig, tournamentType) {
  const config = entryConfig || {}
  if (config.source === 'all_leagues') {
    return 'custom'
  }
  if ((config.team_ids || []).length) {
    return 'manual'
  }
  if ((config.rules || []).length || isLeagueSourcedType(tournamentType)) {
    return 'standings'
  }
  if (Object.keys(config).length > 0) {
    return 'custom'
  }
  return 'standings'
}

/**
 * String team IDs from entry config for the entrant grid.
 */
export function teamIdsFromConfig(entryConfig) {
  return (entryConfig?.team_ids || []).map((id) => String(id))
}

/**
 * True if user has filled any field on an entry rule row.
 */
export function hasStartedEntryRule(rule) {
  if (cleanText(rule.selection) || cleanText(rule.spots) || cleanText(rule.after)) {
    return true
  }
  if (cleanText(rule.scope) === 'league') {
    return Boolean(cleanText(rule.scope))
  }
  return Boolean(cleanText(rule.scope) && cleanText(rule.scope_id))
}

/**
 * Build API entry_config object for club-sourced tournaments.
 */
export function buildClubEntryConfig({
  mode,
  entryRules,
  seeding,
  leagueIds = [],
  selectedTeamIds = [],
  customConfigText = '{}',
}) {
  if (mode === 'custom') {
    try {
      return parseJsonConfig(customConfigText)
    } catch {
      return {}
    }
  }
  if (mode === 'manual') {
    const teamIds = selectedTeamIds.map(optionalInteger).filter(Boolean)
    return teamIds.length ? { team_ids: teamIds } : undefined
  }
  const config = buildEntryConfig({ entryRules, seeding, leagueIds })
  return config.rules?.length ? config : undefined
}

/**
 * Forced team_source for a tournament type, or null if free.
 */
export function lockedTeamSourceForType(type) {
  const value = cleanText(type)
  if (value === 'international') {
    return 'national'
  }
  if (!value) {
    return null
  }
  return 'club'
}

/**
 * True when tournament type forces club or national teams.
 */
export function isTeamSourceLocked(type) {
  return lockedTeamSourceForType(type) !== null
}

/**
 * True when tournament uses national team entrants.
 */
export function isNationalSourced(info) {
  return cleanText(info.team_source) === 'national'
}

/**
 * Nation IDs from entry config groups or flat list.
 */
export function nationIdsFromConfig(entryConfig) {
  const config = entryConfig || {}
  const groups = config.groups || []
  if (groups.length) {
    const ids = []
    for (const group of groups) {
      for (const nationId of group.nation_ids || []) {
        ids.push(String(nationId))
      }
    }
    return [...new Set(ids)]
  }
  return (config.nation_ids || []).map((id) => String(id))
}

/**
 * Build entry_config for national team tournaments.
 */
export function buildNationalEntryConfig({ selectedNationIds, stages }) {
  const nationIds = selectedNationIds.map(optionalInteger).filter(Boolean)
  const firstStage = stages[0]
  const groupNames = (firstStage?.groups || []).map((group) => cleanText(group.name)).filter(Boolean)
  if (!groupNames.length) {
    return { nation_ids: nationIds }
  }
  const groups = groupNames.map((name) => ({ name, nation_ids: [] }))
  nationIds.forEach((nationId, index) => {
    groups[index % groups.length].nation_ids.push(nationId)
  })
  return { groups }
}

/**
 * Normalize group name for API; null means all groups.
 */
export function advancementGroupPayloadValue(value) {
  const trimmed = cleanText(value)
  if (!trimmed || trimmed.toUpperCase() === 'ALL GROUPS') {
    return null
  }
  return trimmed
}

/**
 * Convert API stage objects into editable form state.
 */
export function stagesFromApi(stages = []) {
  return stages.map((stage) => {
    const format = stage.format || 'pool_play'
    const config = stage.config || {}
    return {
      id: stage.id,
      stage_number: stage.stage_number,
      name: stage.name || '',
      format,
      status: stage.status || 'pending',
      current_bracket_round:
        stage.current_bracket_round != null ? String(stage.current_bracket_round) : '',
      config_fields: configFieldsFromConfig(format, config),
      config_extra: extractConfigExtra(format, config),
      groups: (stage.groups || [])
        .filter((group) => !group.synthetic)
        .map((group) => ({ id: group.id, name: group.name || '' })),
      advancement_rules: (stage.advancement_rules || []).map((rule) => ({
        id: rule.id,
        // API null/empty means all groups — show the same ALL GROUPS control as Create.
        from_group: rule.from_group || ALL_GROUPS_VALUE,
        qualifier_type: rule.qualifier_type || '',
        spots: rule.spots != null ? String(rule.spots) : '',
        to_stage: rule.to_stage != null ? String(rule.to_stage) : '',
        to_group: rule.to_group || '',
      })),
    }
  })
}

/**
 * Convert API qualifier rows into editable form state.
 * Cadence-gap siblings (biennial source → two yearly destinations) collapse to one This/Next row.
 */
export function qualifiersFromApi(rows = [], { sourceSeason, tournaments = [], selfTournamentId, selfName, selfAbbreviation } = {}) {
  const selfKey = tournamentSeriesKey({ name: selfName, abbreviation: selfAbbreviation })
  const manualRows = rows.filter((row) => !row?.recipe_id)
  const sorted = [...manualRows].sort((left, right) => Number(left.target_season || 0) - Number(right.target_season || 0))
  const mapped = sorted.map((row) => {
    const edition =
      row.target_edition === BERTH_EDITION_NEXT ||
      (sourceSeason != null && row.target_season != null && Number(row.target_season) > Number(sourceSeason))
        ? BERTH_EDITION_NEXT
        : BERTH_EDITION_THIS
    let seriesKey = cleanText(row.target_series_key)
    if (!seriesKey && row.target_tournament_id) {
      const match = tournaments.find((tournament) => String(tournament.id) === String(row.target_tournament_id))
      seriesKey = match ? tournamentSeriesKey(match) : ''
    }
    if (selfTournamentId && String(row.target_tournament_id) === String(selfTournamentId)) {
      seriesKey = TARGET_TOURNAMENT_SELF
    } else if (selfKey && seriesKey === selfKey) {
      seriesKey = TARGET_TOURNAMENT_SELF
    }
    if (!seriesKey) {
      seriesKey =
        edition === BERTH_EDITION_NEXT && !row.target_tournament_id
          ? TARGET_TOURNAMENT_SELF
          : TARGET_TOURNAMENT_PENDING
    }
    return {
      id: row.id,
      source_stage_number:
        row.source_stage_number != null && row.source_stage_number !== ''
          ? String(row.source_stage_number)
          : '',
      target_series_key: seriesKey,
      edition,
      target_tournament_id: row.target_tournament_id ? String(row.target_tournament_id) : TARGET_TOURNAMENT_PENDING,
      qualifier_type: row.qualifier_type || '',
      spots: row.spots != null ? String(row.spots) : '',
      notes: row.notes || '',
    }
  })
  return collapseCadenceGapQualifierRows(mapped)
}

function collapseCadenceGapQualifierRows(rows) {
  const seen = new Set()
  const collapsed = []
  for (const row of rows) {
    const key = [
      row.target_series_key,
      row.edition,
      row.qualifier_type,
      row.spots,
      row.notes || '',
      row.source_stage_number || '',
    ].join('|')
    if (seen.has(key)) continue
    seen.add(key)
    collapsed.push(row)
  }
  return collapsed
}

/**
 * Hydrate entry rule rows from saved entry_config.
 */
export function entryRulesFromConfig(entryConfig) {
  const config = entryConfig || {}
  return (config.rules || []).map((rule, index) => ({
    id: `entry-${index}`,
    league_id: rule.league_id != null ? String(rule.league_id) : '',
    scope: rule.scope || 'division',
    scope_id: rule.scope_id != null ? String(rule.scope_id) : '',
    selection: rule.selection || 'top_n',
    spots: rule.spots != null ? String(rule.spots) : '',
    after: rule.after != null ? String(rule.after) : '0',
  }))
}

/**
 * Read seeding order/bracket from entry_config.
 */
export function seedingFromConfig(entryConfig) {
  const seeding = entryConfig?.seeding || {}
  return {
    order: seeding.order || 'rule_order',
    bracket: seeding.bracket || 'standard',
  }
}

/**
 * Read bracket seeding options from stage config.
 */
export function bracketSeedingFromConfig(stageConfig = {}) {
  const seeding = stageConfig?.seeding || {}
  let initial = seeding.initial
  if (!initial) {
    if (stageConfig.entry_by_finish) {
      initial = 'split_bracket'
    } else if (stageConfig.cross_pool_seeding === 'interweave') {
      initial = 'interweave'
    } else if (stageConfig.random_first_round) {
      initial = 'random'
    } else {
      initial = 'last_round'
    }
  }
  return {
    initial,
    shuffle_within_band: seeding.shuffle_within_band !== false,
    reseed_each_round: seeding.reseed_each_round !== false,
    reseed_metric: seeding.reseed_metric || 'entry_seed',
  }
}

/**
 * Write bracket seeding back into stage config object.
 */
export function mergeBracketSeedingIntoConfig(stageConfig, seeding) {
  const next = { ...(stageConfig || {}) }
  next.seeding = {
    initial: cleanText(seeding.initial) || 'last_round',
    shuffle_within_band: seeding.shuffle_within_band !== false,
    reseed_each_round: seeding.reseed_each_round !== false,
    reseed_metric: cleanText(seeding.reseed_metric) || 'entry_seed',
  }
  return next
}

/**
 * Build full entry_config from form entry rules and seeding.
 */
export function buildEntryConfig({ entryRules, seeding, leagueIds = [] }) {
  const rules = entryRules
    .filter((rule) => cleanText(rule.scope) && cleanText(rule.selection) && optionalInteger(rule.spots))
    .map((rule) => ({
      league_id: optionalInteger(rule.league_id) ?? (leagueIds.length === 1 ? leagueIds[0] : undefined),
      scope: cleanText(rule.scope),
      scope_id: cleanText(rule.scope) === 'league' ? null : optionalInteger(rule.scope_id),
      selection: cleanText(rule.selection),
      spots: optionalInteger(rule.spots),
      after: optionalInteger(rule.after) ?? 0,
    }))
  const hasWildcards = rules.some((rule) => rule.selection === 'wildcard')
  const order = cleanText(seeding.order) || 'rule_order'
  return {
    league_ids: leagueIds,
    rules,
    seeding: {
      order,
      bracket: cleanText(seeding.bracket) || 'standard',
      // League-standing re-ranks the whole field; do not force winners above wildcards.
      ...(hasWildcards && order !== 'league_standing' ? { wildcards_seeded_last: true } : {}),
    },
  }
}

/**
 * Database stage id. Client-only builder ids (stage-…, sg-…) stay off the payload.
 */
function persistedStageId(stage) {
  const id = stage?.id
  if (typeof id === 'number' && Number.isInteger(id) && id > 0) {
    return id
  }
  if (typeof id === 'string' && /^[1-9]\d*$/.test(id)) {
    return Number(id)
  }
  return undefined
}

/**
 * Convert form stages array to API POST/PATCH payload.
 * Includes the persisted stage id so PATCH updates that row, not the row with the same number.
 */
export function stagesToPayload(stages) {
  return stages.map((stage, index) => {
    const payload = {
      stage_number: optionalInteger(stage.stage_number) ?? index + 1,
      name: cleanText(stage.name),
      format: cleanText(stage.format),
      status: cleanText(stage.status),
      current_bracket_round: optionalInteger(stage.current_bracket_round),
      config: resolveStageConfig(stage),
      groups: stage.groups.map((group) => ({ name: cleanText(group.name) })).filter((group) => group.name),
      advancement_rules: stage.advancement_rules
        .filter((rule) => cleanText(rule.qualifier_type) && optionalInteger(rule.to_stage))
        .map((rule) => ({
          from_group: advancementGroupPayloadValue(rule.from_group),
          qualifier_type: cleanText(rule.qualifier_type),
          spots: optionalInteger(rule.spots) ?? 1,
          to_stage: optionalInteger(rule.to_stage),
          to_group: advancementGroupPayloadValue(rule.to_group),
        })),
    }
    const stageId = persistedStageId(stage)
    if (stageId != null) {
      payload.id = stageId
    }
    return payload
  })
}

/**
 * Display string for team count with configured/estimated hint.
 */
export function formatEntrantCount(count, source) {
  if (count == null || (count === 0 && source === 'unknown')) {
    return '—'
  }
  const label = `${count} team${count === 1 ? '' : 's'}`
  if (source === 'configured') {
    return `${label} (configured)`
  }
  if (source === 'estimated') {
    return `${label} (estimated)`
  }
  return label
}

/**
 * Count entrants configured for stage 1.
 */
export function configuredInitialEntrantCount({
  teamSource,
  entryConfig,
  entryRules = [],
  selectedNationIds = [],
  selectedTeamIds = [],
  firstStage = null,
}) {
  const config = entryConfig || {}
  if (cleanText(teamSource) === 'national') {
    const groups = config.groups || []
    if (groups.length) {
      return groups.reduce((sum, group) => sum + (group.nation_ids || []).length, 0)
    }
    const nationIds = selectedNationIds.length ? selectedNationIds : (config.nation_ids || [])
    return nationIds.filter((id) => optionalInteger(id)).length
  }
  if (config.team_ids?.length) {
    return config.team_ids.length
  }
  if (selectedTeamIds?.length) {
    return selectedTeamIds.map(optionalInteger).filter(Boolean).length
  }
  const rules = entryRules.length ? entryRules : config.rules || []
  const activeRules = rules.filter(
    (rule) => cleanText(rule.scope) && cleanText(rule.selection) && optionalInteger(rule.spots),
  )
  if (activeRules.length) {
    return activeRules.reduce((sum, rule) => sum + optionalInteger(rule.spots) || 0, 0)
  }
  if (firstStage) {
    const configText = firstStage.config_text
    if (configText) {
      try {
        const stageConfig = parseJsonConfig(configText)
        if (stageConfig.team_count != null) {
          return optionalInteger(stageConfig.team_count)
        }
      } catch {
        return null
      }
    }
    try {
      const stageConfig = resolveStageConfig(firstStage)
      if (stageConfig.team_count != null) {
        return optionalInteger(stageConfig.team_count)
      }
    } catch {
      return null
    }
  }
  return null
}

/**
 * Group Count For Stage.
 */
function groupCountForStage(stage) {
  const groups = stage?.groups || []
  const namedGroups = groups.map((group) => cleanText(group.name)).filter(Boolean)
  if (namedGroups.length) {
    return namedGroups.length
  }
  try {
    const stageConfig = resolveStageConfig(stage)
    const configGroups = stageConfig.groups || []
    if (configGroups.length) {
      return configGroups.length
    }
  } catch {
    return 1
  }
  return 1
}

/**
 * Estimate team count per stage from advancement rules.
 */
export function estimateStageEntrantCounts(stages, options = {}) {
  const {
    teamSource,
    entryConfig,
    entryRules = [],
    selectedNationIds = [],
    selectedTeamIds = [],
  } = options
  const counts = new Map()
  const stageList = stages || []

  function getCount(stageIndex) {
    const stage = stageList[stageIndex]
    if (!stage) {
      return { count: 0, source: 'unknown' }
    }
    if (counts.has(stageIndex)) {
      return counts.get(stageIndex)
    }

    if (stageIndex === 0) {
      const configured = configuredInitialEntrantCount({
        teamSource,
        entryConfig,
        entryRules,
        selectedNationIds,
        selectedTeamIds,
        firstStage: stage,
      })
      const result = configured != null ? { count: configured, source: 'configured' } : { count: 0, source: 'unknown' }
      counts.set(stageIndex, result)
      return result
    }

    const inboundRules = []
    for (let fromIndex = 0; fromIndex < stageList.length; fromIndex += 1) {
      const fromStage = stageList[fromIndex]
      for (const rule of fromStage.advancement_rules || []) {
        const toStageNumber = optionalInteger(rule.to_stage)
        const thisStageNumber = optionalInteger(stage.stage_number) ?? stageIndex + 1
        if (toStageNumber === thisStageNumber && cleanText(rule.qualifier_type)) {
          inboundRules.push({ rule, fromIndex })
        }
      }
    }

    if (!inboundRules.length) {
      try {
        const stageConfig = resolveStageConfig(stage)
        if (stageConfig.team_count != null) {
          const result = { count: optionalInteger(stageConfig.team_count) || 0, source: 'configured' }
          counts.set(stageIndex, result)
          return result
        }
      } catch {
        // ignore invalid config while editing
      }
      const result = { count: 0, source: 'unknown' }
      counts.set(stageIndex, result)
      return result
    }

    let estimated = 0
    for (const { rule, fromIndex } of inboundRules) {
      const fromCount = getCount(fromIndex)
      const spots = optionalInteger(rule.spots) ?? 1
      const qualifierType = cleanText(rule.qualifier_type) || 'top_n'
      const appliesToAllGroups = !cleanText(rule.from_group)
      const fromStage = stageList[fromIndex]

      if (qualifierType === 'top_n') {
        estimated += appliesToAllGroups ? spots * groupCountForStage(fromStage) : spots
      } else if (qualifierType === 'rank_n') {
        estimated += appliesToAllGroups ? groupCountForStage(fromStage) : 1
      } else if (qualifierType === 'winner' || qualifierType === 'series_winner') {
        estimated += spots
      } else {
        estimated += Math.min(spots, fromCount.count || spots)
      }
    }

    const result = { count: estimated, source: 'estimated' }
    counts.set(stageIndex, result)
    return result
  }

  return stageList.map((_, index) => getCount(index))
}

/**
 * Entrant count for stage 1 from stage count estimates.
 */
export function totalEntrantCount(stageCounts) {
  if (!stageCounts?.length) {
    return { count: null, source: 'unknown' }
  }
  return stageCounts[0]
}

/**
 * Convert qualifier form rows to API payload.
 */
export function qualifiersToPayload(qualifierSpots, season) {
  return qualifierSpots
    .filter((spot) => cleanText(spot.qualifier_type))
    .map((spot) => {
      const edition = spot.edition === BERTH_EDITION_NEXT ? BERTH_EDITION_NEXT : BERTH_EDITION_THIS
      const seriesKey = cleanText(spot.target_series_key)
      const isPending = !seriesKey || seriesKey === TARGET_TOURNAMENT_PENDING
      const payload = {
        id: typeof spot.id === 'number' ? spot.id : undefined,
        target_series_key: isPending ? null : seriesKey,
        target_tournament_id: null,
        target_season: edition === BERTH_EDITION_NEXT ? season + 1 : season,
        edition,
        qualifier_type: cleanText(spot.qualifier_type),
        spots: optionalInteger(spot.spots) ?? 1,
        notes: cleanText(spot.notes),
      }
      const sourceStageNumber = optionalInteger(spot.source_stage_number)
      if (sourceStageNumber != null) {
        payload.source_stage_number = sourceStageNumber
      }
      return payload
    })
}

export const BERTH_RECIPE_CHAMPION = 'champion'
export const BERTH_RECIPE_FINALISTS = 'finalists'
export const BERTH_RECIPE_TOP_N = 'top_n_stage'
export const BERTH_RECIPE_LEAGUE_PLAYOFF = 'league_playoff'
export const BERTH_RECIPE_LEAGUE_TABLE = 'league_table'
export const PLAYOFF_MODE_TOP_N = 'top_n'
export const PLAYOFF_MODE_DIVISION = 'division_wildcards'

export const berthRecipeKindOptions = [
  { value: BERTH_RECIPE_CHAMPION, label: 'Stage champion' },
  { value: BERTH_RECIPE_FINALISTS, label: 'Finalists (winner + runner-up)' },
  { value: BERTH_RECIPE_TOP_N, label: 'Top N from stage' },
  { value: BERTH_RECIPE_LEAGUE_PLAYOFF, label: 'League playoff berths' },
  { value: BERTH_RECIPE_LEAGUE_TABLE, label: 'League table berths (no playoffs)' },
]

/**
 * Blank named berth recipe for the authoring form.
 */
export function createBerthRecipe(id) {
  return {
    id,
    kind: BERTH_RECIPE_CHAMPION,
    edition: BERTH_EDITION_THIS,
    target_series_key: TARGET_TOURNAMENT_SELF,
    source_stage_number: '1',
    spots: '1',
    playoff_mode: PLAYOFF_MODE_TOP_N,
    top_n: '6',
    wildcard_spots: '1',
    source_league_id: '',
    notes: '',
  }
}

/**
 * True when a recipe row has been started.
 */
export function hasStartedBerthRecipe(recipe) {
  return Boolean(cleanText(recipe?.kind))
}

/**
 * API rows → form state. Omits nothing the commissioner authored.
 */
export function recipesFromApi(rows = []) {
  return (rows || []).map((row) => ({
    id: row.id,
    kind: row.kind || BERTH_RECIPE_CHAMPION,
    edition: row.edition === BERTH_EDITION_NEXT ? BERTH_EDITION_NEXT : BERTH_EDITION_THIS,
    target_series_key: cleanText(row.target_series_key) || TARGET_TOURNAMENT_SELF,
    source_stage_number: row.source_stage_number != null ? String(row.source_stage_number) : '1',
    spots: row.spots != null ? String(row.spots) : '1',
    playoff_mode: row.playoff_mode || PLAYOFF_MODE_TOP_N,
    top_n: row.top_n != null ? String(row.top_n) : row.spots != null ? String(row.spots) : '6',
    wildcard_spots: row.wildcard_spots != null ? String(row.wildcard_spots) : '0',
    source_league_id: row.source_league_id != null ? String(row.source_league_id) : '',
    notes: row.notes || '',
  }))
}

/**
 * Form recipes → create/update payload. Rules only — no club ids.
 */
export function recipesToPayload(recipes = []) {
  return recipes.filter(hasStartedBerthRecipe).map((recipe) => {
    const kind = cleanText(recipe.kind)
    const edition = recipe.edition === BERTH_EDITION_NEXT ? BERTH_EDITION_NEXT : BERTH_EDITION_THIS
    const payload = {
      id: typeof recipe.id === 'number' ? recipe.id : undefined,
      kind,
      edition,
      target_series_key: cleanText(recipe.target_series_key) || TARGET_TOURNAMENT_SELF,
      notes: cleanText(recipe.notes),
    }
    if (kind === BERTH_RECIPE_LEAGUE_PLAYOFF) {
      payload.playoff_mode = recipe.playoff_mode === PLAYOFF_MODE_DIVISION ? PLAYOFF_MODE_DIVISION : PLAYOFF_MODE_TOP_N
      payload.top_n = optionalInteger(recipe.top_n) ?? optionalInteger(recipe.spots) ?? 1
      payload.wildcard_spots = optionalInteger(recipe.wildcard_spots) ?? 0
      payload.spots = payload.top_n
      const leagueId = optionalInteger(recipe.source_league_id)
      if (leagueId) {
        payload.source_league_id = leagueId
      }
    } else if (kind === BERTH_RECIPE_LEAGUE_TABLE) {
      payload.spots = optionalInteger(recipe.spots) ?? optionalInteger(recipe.top_n) ?? 1
      payload.top_n = payload.spots
      const leagueId = optionalInteger(recipe.source_league_id)
      if (leagueId) {
        payload.source_league_id = leagueId
      }
    } else {
      payload.source_stage_number = optionalInteger(recipe.source_stage_number) ?? 1
      payload.spots = optionalInteger(recipe.spots) ?? optionalInteger(recipe.top_n) ?? 1
      if (kind === BERTH_RECIPE_TOP_N) {
        payload.top_n = payload.spots
      }
    }
    return payload
  })
}

/**
 * Authoring error for a started recipe, or null.
 */
export function berthRecipeError(recipe) {
  if (!hasStartedBerthRecipe(recipe)) {
    return null
  }
  if (!cleanText(recipe.target_series_key)) {
    return 'Each berth recipe needs a destination tournament.'
  }
  if (recipe.kind === BERTH_RECIPE_TOP_N && !(optionalInteger(recipe.spots) || optionalInteger(recipe.top_n))) {
    return 'Top N from stage needs a spot count.'
  }
  if (recipe.kind === BERTH_RECIPE_LEAGUE_PLAYOFF && recipe.playoff_mode !== PLAYOFF_MODE_DIVISION) {
    if (!(optionalInteger(recipe.top_n) || optionalInteger(recipe.spots))) {
      return 'League playoff top N needs a spot count.'
    }
  }
  if (recipe.kind === BERTH_RECIPE_LEAGUE_TABLE && !optionalInteger(recipe.source_league_id)) {
    return 'League table berths need a source league.'
  }
  if (recipe.kind === BERTH_RECIPE_LEAGUE_TABLE && !(optionalInteger(recipe.spots) || optionalInteger(recipe.top_n))) {
    return 'League table berths need a spot count.'
  }
  return null
}

function withCloneIds(rows, prefix) {
  return (rows || []).map((row, index) => ({
    ...row,
    id: row.id || `${prefix}-${index + 1}`,
  }))
}

/**
 * Map a GET /api/tournaments/:id/clone-template body into Create Tournament form state.
 * Name, abbreviation, and season stay editable. The POST on save assigns the new id.
 */
export function formFromTournamentCloneTemplate(template = {}) {
  const entryConfig = template.entry_config || null
  const clubEntryMode = clubEntryModeFromConfig(entryConfig, template.type)
  const leagueIds = entryConfig?.league_ids?.length
    ? entryConfig.league_ids
    : template.league_id != null
      ? [template.league_id]
      : []
  const info = {
    name: template.name || '',
    abbreviation: template.abbreviation || '',
    type: template.type || 'league_cup',
    team_source: template.team_source || 'club',
    age_band: template.age_band || '',
    season: template.season != null ? String(template.season) : '',
    insert_after_schedule_id: template.insert_after_schedule_id || 'before_league',
    league_id: template.league_id != null ? String(template.league_id) : '',
    logo_path: template.logo_path || '',
    status: template.status || 'upcoming',
    is_recurring: Boolean(template.is_recurring),
    recurrence_years: template.recurrence_years != null ? String(template.recurrence_years) : '',
    prestige: template.prestige != null ? String(template.prestige) : '5',
    host_sites: Array.isArray(template.host_sites) ? template.host_sites : [],
    host_recurrence: template.host_recurrence || '',
    rule_pack_override: Boolean(template.rule_pack),
    rule_pack: template.rule_pack ? rulePackFormFields(template.rule_pack) : null,
  }
  const lockedSource = lockedTeamSourceForType(info.type)
  if (lockedSource) {
    info.team_source = lockedSource
  }
  const stages = stagesFromApi(template.stages || []).map((stage, index) => ({
    ...stage,
    id: stage.id || `stage-clone-${index + 1}`,
    groups: withCloneIds(stage.groups, `group-clone-${index + 1}`),
    advancement_rules: withCloneIds(stage.advancement_rules, `adv-clone-${index + 1}`),
  }))
  return {
    info,
    stages,
    qualifierSpots: withCloneIds(
      qualifiersFromApi(template.qualifier_spots || [], {
        sourceSeason: template.season,
        selfName: template.name,
        selfAbbreviation: template.abbreviation,
      }),
      'qualifier-clone',
    ),
    berthRecipes: withCloneIds(recipesFromApi(template.berth_recipes || []), 'recipe-clone'),
    entryRules: entryRulesFromConfig(entryConfig),
    seeding: seedingFromConfig(entryConfig),
    attachedLeagueIds: leagueIds.map(String),
    selectedNationIds: nationIdsFromConfig(entryConfig),
    clubEntryMode,
    selectedTeamIds: teamIdsFromConfig(entryConfig),
    customConfigText: clubEntryMode === 'custom' ? stringifyConfig(entryConfig) : '{}',
  }
}
