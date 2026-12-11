/*
 * FILE GUIDE — CreateTournament.jsx
 * What this is: Wizard to create a tournament from scratch or CSV.
 * What the user sees: Multi-step form for stages, entries, advancement.
 * API endpoints: POST /api/tournaments, /api/tournaments/import-csv,
 *   GET /api/tournaments/:id/clone-template
 */
// --- Section: Imports ---
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { YOUTH_AGE_BANDS, YOUTH_TOURNAMENT_TEMPLATES, applyYouthTemplate } from '../lib/youthTournamentTemplates.js'
import { ClubEntrantsPanel } from '../components/ClubEntrantsPanel.jsx'
import { NationalEntrantsPanel } from '../components/NationalEntrantsPanel.jsx'
import {
  ActionButton,
  AuthoringDensity,
  AuthoringErrorBoundary,
  AuthoringGuideRail,
  AuthoringPageGrid,
  ExampleBlock,
  Field,
  FieldGrid,
  HelpCallout,
  HelpFieldGuide,
  HelpList,
  HelpPanel,
  HelpText,
  JsonPreview,
  SectionNavigator,
  SelectInput,
  StatPill,
  StatPillGrid,
  StatusBanner,
  TextAreaInput,
  TextInput,
  ToggleField,
} from '../components/AuthoringKit.jsx'
import { TournamentRulePackSection } from '../components/RulePackFields.jsx'
import { postJson, useApiAction, useJson } from '../lib/api.js'
import { rulePackToApi } from '../lib/rulePack.js'
import { clearAuthoringDraft, readAuthoringDraft, writeAuthoringDraft } from '../lib/authoringDraft.js'
import { AUTHORING_TOURNAMENT_DRAFT_KEY } from '../lib/storageKeys.js'
import {
  calendarPositionOptions,
  resolveCalendarPositionValue,
} from '../lib/calendarPosition.js'
import {
  BERTH_EDITION_NEXT,
  BERTH_EDITION_THIS,
  TARGET_TOURNAMENT_SELF,
  berthTargetLabel,
  allowsMultiLeagueClubEntrants,
  buildClubEntryConfig,
  clubEntryModeFromConfig,
  clubStandingsLeagueIds,
  defaultRecurrenceForType,
  estimateStageEntrantCounts,
  formFromTournamentCloneTemplate,
  formatEntrantCount,
  hasStartedEntryRule,
  berthRecipeError,
  createBerthRecipe,
  hasStartedQualifierSpot,
  isAmericasLeagueRegion,
  isClubSourced,
  isGacType,
  isLeagueSourcedType,
  isNationalSourced,
  qualifiersToPayload,
  recipesToPayload,
  totalEntrantCount,
  tournamentSeriesOptions,
} from '../lib/tournamentAuthoring.js'
import {
  configFieldsFromConfig,
  defaultConfigFields,
  extractConfigExtra,
  resolveStageConfig,
  validateStageConfigFields,
} from '../lib/stageConfigForm.js'
import BerthRecipesEditor from '../components/BerthRecipesEditor.jsx'
import StageConfigFields from '../components/StageConfigFields.jsx'
import StageListCard from '../components/StageListCard.jsx'
import StageGraphBuilder, { StageReorderButtons } from '../components/StageGraphBuilder.jsx'
import { reorderStages, stageGraphErrorMessage } from '../lib/stageGraph.js'
import TournamentHostFields from '../components/TournamentHostFields.jsx'
import { defaultHostRecurrence } from '../lib/tournamentHostSites.js'
import { LogoPathAutofillField } from '../components/LogoPathAutofillField.jsx'


// --- Section: Constants ---
const DRAFT_STORAGE_KEY = AUTHORING_TOURNAMENT_DRAFT_KEY

const sections = [
  { id: 'tournament-info', label: 'Tournament Info' },
  { id: 'tournament-host', label: 'Host sites' },
  { id: 'tournament-entry-rules', label: 'Club Entrants' },
  { id: 'tournament-national-entrants', label: 'National Entrants' },
  { id: 'tournament-stages', label: 'Stages' },
  { id: 'tournament-qualifiers', label: 'Downstream Berths' },
  { id: 'tournament-import', label: 'CSV Import' },
]

const teamSourceOptions = [
  { value: 'club', label: 'Club teams (from leagues)' },
  { value: 'national', label: 'National teams (from nations)' },
]

const tournamentTypeOptions = [
  { value: 'international', label: 'International' },
  { value: 'postseason_i', label: 'Postseason I' },
  { value: 'postseason_ii', label: 'Postseason II' },
  { value: 'gac', label: 'GAC (Global Assembly of Champions)' },
  { value: 'league_cup', label: 'League Cup' },
]

const stageFormatOptions = [
  { value: 'pool_play', label: 'Pool Play' },
  { value: 'swiss_pool_race', label: 'Swiss Race' },
  { value: 'swiss', label: 'Swiss (fixed rounds)' },
  { value: 'single_elim', label: 'Single Elimination' },
  { value: 'double_elim', label: 'Double Elimination' },
  { value: 'triple_elim', label: 'Triple Elimination' },
  { value: 'best_of_series', label: 'Best-of Series' },
]

function stageFormatLabel(format) {
  return stageFormatOptions.find((option) => option.value === format)?.label || format || 'No format'
}

const advancementQualifierTypes = ['top_n', 'rank_n', 'winner', 'series_winner', 'round_winners', 'race_qualified']

const downstreamQualifierTypes = [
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

const stageStatusOptions = [
  { value: 'pending', label: 'Pending' },
  { value: 'active', label: 'Active' },
  { value: 'complete', label: 'Complete' },
]

const tournamentStatusOptions = [
  { value: 'upcoming', label: 'Upcoming' },
  { value: 'active', label: 'Active' },
  { value: 'complete', label: 'Complete' },
]

const ALL_GROUPS_VALUE = 'ALL GROUPS'

/**
 * Next Id.
 */
function nextId(prefix) {
  return `${prefix}-${Math.random().toString(36).slice(2, 10)}`
}

/**
 * Trim string or return undefined if empty.
 */
function cleanText(value) {
  const trimmed = value?.trim()
  return trimmed ? trimmed : undefined
}

/**
 * Is All Groups Value.
 */
function isAllGroupsValue(value) {
  return cleanText(value)?.toUpperCase() === ALL_GROUPS_VALUE
}

/**
 * Normalize group name for API; null means all groups.
 */
function advancementGroupPayloadValue(value) {
  return isAllGroupsValue(value) ? undefined : cleanText(value)
}

/**
 * Stage Group Name Options.
 */
function stageGroupNameOptions(stage) {
  const seen = new Set()
  return stage.groups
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
 * Destination Stage Group Name Options.
 */
function destinationStageGroupNameOptions(stages, toStageValue) {
  const toStageNumber = optionalInteger(toStageValue)
  if (!toStageNumber) {
    return []
  }
  return stageGroupNameOptions(stages[toStageNumber - 1] ?? { groups: [] })
}

/**
 * Forced team_source for a tournament type, or null if free.
 */
function lockedTeamSourceForType(type) {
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
function isTeamSourceLocked(type) {
  return lockedTeamSourceForType(type) !== null
}

/**
 * Team Source Lock Hint.
 */
function teamSourceLockHint(type) {
  const value = cleanText(type)
  if (value === 'international') {
    return 'International tournaments use national teams only.'
  }
  if (value) {
    return 'This tournament type uses club teams from leagues only.'
  }
  return null
}

/**
 * True for postseason types tied to one league.
 */
function isSingleLeagueSourcedType(type) {
  const value = cleanText(type)
  return value === 'postseason' || value === 'postseason_i'
}

/**
 * Parse integer from form input, undefined if blank, null if invalid.
 */
function optionalInteger(value) {
  if (value === '' || value === null || value === undefined) {
    return undefined
  }

  const parsed = Number.parseInt(String(value), 10)
  return Number.isNaN(parsed) ? undefined : parsed
}

/**
 * Parse JSON config text from an authoring textarea.
 */
function parseJsonConfig(text) {
  const trimmed = text?.trim()
  if (!trimmed) {
    return {}
  }

  try {
    return JSON.parse(trimmed)
  } catch {
    return { __invalidJson: true }
  }
}

/**
 * Create Group.
 */
function createGroup(name = 'Group A') {
  return {
    id: nextId('group'),
    name,
  }
}

/**
 * Create Advancement Rule.
 */
function createAdvancementRule() {
  return {
    id: nextId('advancement'),
    from_group: '',
    qualifier_type: '',
    spots: '1',
    to_stage: '',
    to_group: '',
  }
}

/**
 * Create Stage.
 */
function createStage(index = 0) {
  const stageNumber = index + 1
  const format = stageNumber === 1 ? 'pool_play' : 'single_elim'
  return {
    id: nextId('stage'),
    name: stageNumber === 1 ? 'Group Stage' : `Stage ${stageNumber}`,
    format,
    status: 'pending',
    current_bracket_round: '',
    config_fields: defaultConfigFields(format),
    config_extra: {},
    groups: stageNumber === 1 ? [createGroup('Group A')] : [],
    advancement_rules: [],
  }
}

/**
 * Migrate legacy draft stages that still store config_text JSON.
 */
function normalizeStage(stage) {
  if (!stage) {
    return createStage(0)
  }
  if (stage.config_fields) {
    return {
      ...stage,
      config_extra: stage.config_extra || {},
    }
  }
  if (stage.config_text != null) {
    try {
      const config = parseJsonConfig(stage.config_text)
      if (config?.__invalidJson) {
        return {
          ...stage,
          config_fields: defaultConfigFields(stage.format || 'pool_play'),
          config_extra: {},
        }
      }
      return {
        ...stage,
        config_fields: configFieldsFromConfig(stage.format || 'pool_play', config),
        config_extra: extractConfigExtra(stage.format || 'pool_play', config),
      }
    } catch {
      return {
        ...stage,
        config_fields: defaultConfigFields(stage.format || 'pool_play'),
        config_extra: {},
      }
    }
  }
  return {
    ...stage,
    config_fields: defaultConfigFields(stage.format || 'pool_play'),
    config_extra: {},
  }
}

/**
 * Create Entry Rule.
 */
function createEntryRule() {
  return {
    id: nextId('entry'),
    league_id: '',
    scope: 'division',
    scope_id: '',
    selection: 'top_n',
    spots: '1',
    after: '0',
  }
}

/**
 * Create Qualifier Spot.
 */
function createQualifierSpot() {
  return {
    id: nextId('qualifier'),
    target_series_key: TARGET_TOURNAMENT_SELF,
    edition: BERTH_EDITION_THIS,
    target_tournament_id: TARGET_TOURNAMENT_SELF,
    qualifier_type: '',
    spots: '',
    notes: '',
  }
}

/**
 * Has Started Advancement Rule.
 */
function hasStartedAdvancementRule(rule) {
  return [rule.from_group, rule.qualifier_type, rule.spots, rule.to_stage, rule.to_group].some((value) => cleanText(value))
}

/**
 * Build entry_config for national team tournaments.
 */
function buildNationalEntryConfig({ selectedNationIds, stages }) {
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
 * Build Tournament Payload.
 */
function buildTournamentPayload({
  info,
  stages,
  qualifierSpots,
  berthRecipes = [],
  entryRules,
  seeding,
  attachedLeagueIds = [],
  selectedNationIds = [],
  clubEntryMode = 'standings',
  selectedTeamIds = [],
  customConfigText = '{}',
}) {
  const season = optionalInteger(info.season)
  const payload = {
    name: cleanText(info.name),
    type: cleanText(info.type),
    team_source: cleanText(info.team_source) || 'club',
    season,
    insert_after_schedule_id: info.insert_after_schedule_id || 'before_league',
    league_id: isSingleLeagueSourcedType(info.type) ? optionalInteger(info.league_id) : undefined,
    logo_path: cleanText(info.logo_path),
    status: cleanText(info.status),
    is_recurring: info.is_recurring,
    recurrence_years: info.is_recurring ? optionalInteger(info.recurrence_years) : undefined,
    prestige: optionalInteger(info.prestige) ?? 5,
    abbreviation: cleanText(info.abbreviation) || undefined,
    age_band: cleanText(info.age_band) || null,
    rule_pack: info.rule_pack_override ? rulePackToApi(info.rule_pack) : null,
    host_sites: Array.isArray(info.host_sites) ? info.host_sites : [],
    host_recurrence: info.is_recurring
      ? (info.host_recurrence || defaultHostRecurrence(info.abbreviation))
      : 'clear',
    stages: stages.map((stage, index) => ({
      stage_number: index + 1,
      name: cleanText(stage.name),
      format: cleanText(stage.format),
      status: cleanText(stage.status),
      current_bracket_round: optionalInteger(stage.current_bracket_round),
      config: resolveStageConfig(stage),
      groups: stage.groups
        .map((group) => ({ name: cleanText(group.name) }))
        .filter((group) => group.name),
      advancement_rules: stage.advancement_rules
        .filter(hasStartedAdvancementRule)
        .map((rule) => ({
          from_group: advancementGroupPayloadValue(rule.from_group),
          qualifier_type: cleanText(rule.qualifier_type),
          spots: optionalInteger(rule.spots),
          to_stage: optionalInteger(rule.to_stage),
          to_group: advancementGroupPayloadValue(rule.to_group),
        })),
    })),
    qualifier_spots: qualifiersToPayload(qualifierSpots.filter(hasStartedQualifierSpot), season),
    berth_recipes: recipesToPayload(berthRecipes),
  }
  if (isNationalSourced(info)) {
    payload.entry_config = buildNationalEntryConfig({ selectedNationIds, stages })
  } else if (isGacType(info.type)) {
    // GAC assembles from inbound berths (playoff winner + league at-large), not entry_config.
  } else if (isClubSourced(info)) {
    const leagueIds = clubStandingsLeagueIds({
      type: info.type,
      attachedLeagueIds,
      leagueId: info.league_id,
    })
    const entryConfig = buildClubEntryConfig({
      mode: isLeagueSourcedType(info.type) ? 'standings' : clubEntryMode,
      entryRules,
      seeding,
      leagueIds,
      selectedTeamIds,
      customConfigText,
    })
    if (entryConfig !== undefined) {
      payload.entry_config = entryConfig
    }
  }
  return payload
}

/**
 * Validate League Sourced Entries.
 */
function validateMultiLeagueStandingsEntries({ entryRules, seeding, attachedLeagueIds, requireRules }) {
  if (!attachedLeagueIds.length) {
    return 'Attach at least one league for multi-league entrant rules.'
  }

  const enteredRules = entryRules.filter(hasStartedEntryRule)
  if (requireRules && !enteredRules.length) {
    return 'League-sourced tournaments need at least one league entrant rule (who gets invited from standings).'
  }
  if (!enteredRules.length) {
    return null
  }

  const attachedIdSet = new Set(attachedLeagueIds.map(String))
  const invalidEntryRule = enteredRules.find((rule) => {
    if (!cleanText(rule.scope) || !cleanText(rule.selection) || !optionalInteger(rule.spots)) {
      return true
    }
    if (cleanText(rule.scope) !== 'league' && !optionalInteger(rule.scope_id)) {
      return true
    }
    if (!attachedIdSet.has(String(rule.league_id))) {
      return true
    }
    return false
  })
  if (invalidEntryRule) {
    return 'Each league entrant rule needs an attached league, scope, selection, spots, and a division/subleague when scope is not the whole league.'
  }
  if (!cleanText(seeding.order)) {
    return 'Choose a seeding order for league entrants.'
  }
  return null
}

/**
 * Validate League Sourced Entries.
 */
function validateLeagueSourcedEntries({ info, entryRules, seeding, attachedLeagueIds }) {
  const type = cleanText(info.type)
  if (type === 'postseason_i' && !optionalInteger(info.league_id)) {
    return 'Postseason I tournaments must be associated with a league.'
  }
  if (type === 'postseason' && !optionalInteger(info.league_id)) {
    return 'Postseason I tournaments must be associated with a league.'
  }
  if (allowsMultiLeagueClubEntrants(type)) {
    return validateMultiLeagueStandingsEntries({
      entryRules,
      seeding,
      attachedLeagueIds,
      requireRules: true,
    })
  }

  const enteredRules = entryRules.filter(hasStartedEntryRule)
  if (!enteredRules.length) {
    return 'League-sourced tournaments need at least one league entrant rule (who gets invited from standings).'
  }

  const invalidEntryRule = enteredRules.find((rule) => {
    if (!cleanText(rule.scope) || !cleanText(rule.selection) || !optionalInteger(rule.spots)) {
      return true
    }
    if (cleanText(rule.scope) !== 'league' && !optionalInteger(rule.scope_id)) {
      return true
    }
    return false
  })
  if (invalidEntryRule) {
    return 'Each league entrant rule needs scope, selection, spots, and a division/subleague when scope is not the whole league.'
  }
  if (!cleanText(seeding.order)) {
    return 'Choose a seeding order for league entrants.'
  }
  return null
}

/**
 * Validate National Sourced Entries.
 */
function validateNationalSourcedEntries({ selectedNationIds }) {
  const nationIds = selectedNationIds.map(optionalInteger).filter(Boolean)
  if (!nationIds.length) {
    return 'National-sourced tournaments need at least one nation selected.'
  }
  return null
}

/**
 * Validate Club Sourced Entries.
 */
function validateClubSourcedEntries({
  info,
  clubEntryMode,
  entryRules,
  seeding,
  attachedLeagueIds,
  selectedTeamIds,
  customConfigText,
}) {
  if (isLeagueSourcedType(info.type)) {
    return validateLeagueSourcedEntries({ info, entryRules, seeding, attachedLeagueIds })
  }
  if (isGacType(info.type)) {
    return null
  }
  if (clubEntryMode === 'manual' && !selectedTeamIds.map(optionalInteger).filter(Boolean).length) {
    return 'Pick at least one club team, or choose a different entry method.'
  }
  if (clubEntryMode === 'custom' && cleanText(customConfigText)) {
    try {
      parseJsonConfig(customConfigText)
    } catch {
      return 'Entry config JSON is invalid.'
    }
  }
  if (clubEntryMode === 'standings' && entryRules.some(hasStartedEntryRule)) {
    if (allowsMultiLeagueClubEntrants(info.type)) {
      return validateMultiLeagueStandingsEntries({
        entryRules,
        seeding,
        attachedLeagueIds,
        requireRules: false,
      })
    }
    const enteredRules = entryRules.filter(hasStartedEntryRule)
    const invalidEntryRule = enteredRules.find(
      (rule) =>
        !cleanText(rule.scope) ||
        !cleanText(rule.selection) ||
        !optionalInteger(rule.spots) ||
        (cleanText(rule.scope) !== 'league' && !optionalInteger(rule.scope_id)),
    )
    if (invalidEntryRule) {
      return 'Each league entrant rule needs scope, selection, spots, and a division/subleague when scope is not the whole league.'
    }
    if (!cleanText(seeding.order)) {
      return 'Choose a seeding order for league entrants.'
    }
  }
  return null
}

/**
 * Validate Tournament Form.
 */
function validateTournamentForm({
  info,
  stages,
  qualifierSpots,
  berthRecipes = [],
  entryRules,
  seeding,
  attachedLeagueIds = [],
  selectedNationIds = [],
  clubEntryMode = 'standings',
  selectedTeamIds = [],
  customConfigText = '{}',
}) {
  if (!cleanText(info.name) || !cleanText(info.type) || !optionalInteger(info.season)) {
    return 'Complete the tournament name, type, and season before saving.'
  }

  if (!cleanText(info.team_source)) {
    return 'Choose whether entrants are club teams or national teams.'
  }
  if (cleanText(info.age_band)?.toLowerCase() === 'u15') {
    return 'There is no U15 tournament. Choose U18 or U21.'
  }
  if (cleanText(info.age_band) && cleanText(info.team_source) !== 'national') {
    return 'U18 and U21 tournaments use national teams.'
  }

  const lockedSource = lockedTeamSourceForType(info.type)
  if (lockedSource && cleanText(info.team_source) !== lockedSource) {
    return `Team source must be ${lockedSource} for ${cleanText(info.type)} tournaments.`
  }

  if (isNationalSourced(info)) {
    const nationalError = validateNationalSourcedEntries({ selectedNationIds })
    if (nationalError) {
      return nationalError
    }
  } else if (isClubSourced(info)) {
    const clubSourcedError = validateClubSourcedEntries({
      info,
      clubEntryMode,
      entryRules,
      seeding,
      attachedLeagueIds,
      selectedTeamIds,
      customConfigText,
    })
    if (clubSourcedError) {
      return clubSourcedError
    }
  }

  if (info.is_recurring && !optionalInteger(info.recurrence_years)) {
    return 'Recurring tournaments need a recurrence year interval.'
  }

  if (!stages.length) {
    return 'Add at least one stage before creating the tournament.'
  }

  for (let index = 0; index < stages.length; index += 1) {
    const stage = stages[index]

    if (!cleanText(stage.name) || !cleanText(stage.format)) {
      return `Stage ${index + 1} needs both a name and a format.`
    }

    if (stage.groups.some((group) => !cleanText(group.name))) {
      return `Every group in stage ${index + 1} needs a name.`
    }

    const fieldError = validateStageConfigFields(stage.format, stage.config_fields || {}, stage.groups || [])
    if (fieldError) {
      return `Stage ${index + 1} config: ${fieldError}`
    }

    try {
      resolveStageConfig(stage)
    } catch {
      return `Stage ${index + 1} has invalid stage config.`
    }

    const enteredRules = stage.advancement_rules.filter(hasStartedAdvancementRule)
    const invalidRule = enteredRules.find(
      (rule) => !cleanText(rule.qualifier_type) || !optionalInteger(rule.spots) || !optionalInteger(rule.to_stage),
    )

    if (invalidRule) {
      return `Each advancement rule in stage ${index + 1} needs an advancement type, team count, and destination stage.`
    }

    const outOfRangeRule = enteredRules.find((rule) => {
      const toStage = optionalInteger(rule.to_stage)
      return toStage < 1 || toStage > stages.length
    })

    if (outOfRangeRule) {
      return `Stage ${index + 1} points to a destination stage that does not exist yet.`
    }
  }

  const graphError = stageGraphErrorMessage(stages)
  if (graphError) {
    return graphError
  }

  const enteredQualifierSpots = qualifierSpots.filter(hasStartedQualifierSpot)
  const invalidQualifier = enteredQualifierSpots.find(
    (spot) =>
      !cleanText(spot.target_series_key) ||
      !cleanText(spot.qualifier_type) ||
      !optionalInteger(spot.spots),
  )
  if (invalidQualifier) {
    return 'Each downstream berth row needs a destination tournament, This/Next edition, berth type, and spot count.'
  }

  const invalidRecipe = berthRecipes.map(berthRecipeError).find(Boolean)
  if (invalidRecipe) {
    return invalidRecipe
  }

  return null
}

/**
 * Create Default Info.
 */
function createDefaultInfo() {
  return {
    name: '',
    type: 'international',
    team_source: 'national',
    season: '2026',
    insert_after_schedule_id: 'before_league',
    league_id: '',
    logo_path: '',
    status: 'upcoming',
    is_recurring: false,
    recurrence_years: '',
    prestige: '5',
    host_sites: [],
    host_recurrence: '',
    rule_pack_override: false,
    rule_pack: null,
    age_band: '',
    abbreviation: '',
  }
}

/**
 * Create Default Seeding.
 */
function createDefaultSeeding() {
  return {
    order: 'rule_order',
    bracket: 'standard',
  }
}

/**
 * Create new tournament authoring wizard page.
 */
function CreateTournament() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const cloneFrom = searchParams.get('cloneFrom')
  const savedDraft = useMemo(
    () => (cloneFrom ? null : readAuthoringDraft(DRAFT_STORAGE_KEY)),
    [cloneFrom],
  )
  const existingTournaments = useJson('/api/tournaments')
  const leagues = useJson('/api/leagues')
  const worldRules = useJson('/api/world/rule-pack')
  const nations = useJson('/api/nations')
  const teams = useJson('/api/teams/picker')
  const [info, setInfo] = useState(() => {
    const base = {
      ...createDefaultInfo(),
      ...(savedDraft?.info ?? {}),
    }
    if (!Array.isArray(base.host_sites)) {
      base.host_sites =
        base.host_nation_id || base.host_ballpark_id
          ? [{ nation_id: base.host_nation_id || null, ballpark_id: base.host_ballpark_id || null }]
          : []
    }
    const lockedSource = lockedTeamSourceForType(base.type)
    return lockedSource ? { ...base, team_source: lockedSource } : base
  })
  const calendar = useJson(info.season ? `/api/calendar/${info.season}` : null, {
    enabled: Boolean(optionalInteger(info.season)),
    deps: [info.season],
  })
  const calendarRows = calendar.data || []
  const [stages, setStages] = useState(() =>
    (savedDraft?.stages ?? [createStage(0)]).map((stage) => normalizeStage(stage)),
  )
  const [stageEditorMode, setStageEditorMode] = useState('list')
  const [qualifierSpots, setQualifierSpots] = useState(() => savedDraft?.qualifierSpots ?? [])
  const [berthRecipes, setBerthRecipes] = useState(() => savedDraft?.berthRecipes ?? [])
  const [entryRules, setEntryRules] = useState(() => savedDraft?.entryRules ?? [createEntryRule()])
  const [selectedNationIds, setSelectedNationIds] = useState(() => savedDraft?.selectedNationIds ?? [])
  const [seeding, setSeeding] = useState(
    () =>
      savedDraft?.seeding ?? {
        order: 'rule_order',
        bracket: 'standard',
      },
  )
  const [attachedLeagueIds, setAttachedLeagueIds] = useState(() => savedDraft?.attachedLeagueIds ?? [])
  const [clubEntryMode, setClubEntryMode] = useState(
    () => savedDraft?.clubEntryMode ?? clubEntryModeFromConfig(null, savedDraft?.info?.type ?? 'league_cup'),
  )
  const [selectedTeamIds, setSelectedTeamIds] = useState(() => savedDraft?.selectedTeamIds ?? [])
  const [customConfigText, setCustomConfigText] = useState(() => savedDraft?.customConfigText ?? '{}')
  const [csvText, setCsvText] = useState(() => savedDraft?.csvText ?? '')
  const [notice, setNotice] = useState(null)
  const [draftRestored] = useState(() => Boolean(savedDraft))
  const [cloneReady, setCloneReady] = useState(false)
  const cloneApplied = useRef(false)
  const cloneTemplate = useJson(cloneFrom ? `/api/tournaments/${cloneFrom}/clone-template` : null, {
    enabled: Boolean(cloneFrom),
    deps: [cloneFrom],
  })

  const createTournamentAction = useApiAction((payload) => postJson('/api/tournaments', payload))
  const importTournamentAction = useApiAction((payload) => postJson('/api/tournaments/import-csv', payload))

  const inheritedPack = useMemo(() => {
    const league = (leagues.data || []).find((row) => String(row.id) === String(info.league_id))
    return league || worldRules.data?.pack || null
  }, [leagues.data, info.league_id, worldRules.data])

  const leagueId = optionalInteger(info.league_id)
  const leagueStructure = useJson(leagueId ? `/api/leagues/${leagueId}/divisions` : null, { enabled: Boolean(leagueId) })
  const isMultiLeague =
    allowsMultiLeagueClubEntrants(info.type) &&
    (isLeagueSourcedType(info.type) || clubEntryMode === 'standings')
  const attachedLeagues = useMemo(
    () => (leagues.data || []).filter((league) => attachedLeagueIds.includes(String(league.id))),
    [attachedLeagueIds, leagues.data],
  )
  const americasLeagueIds = useMemo(
    () => (leagues.data || []).filter((league) => isAmericasLeagueRegion(league.region)).map((league) => String(league.id)),
    [leagues.data],
  )

  const visibleSections = useMemo(
    () =>
      sections.filter((section) => {
        if (section.id === 'tournament-entry-rules') {
          return isClubSourced(info)
        }
        if (section.id === 'tournament-national-entrants') {
          return isNationalSourced(info)
        }
        return true
      }),
    [info.type, info.team_source],
  )

  const payloadPreview = useMemo(
    () =>
      buildTournamentPayload({
        info,
        stages,
        qualifierSpots,
        berthRecipes,
        entryRules,
        seeding,
        attachedLeagueIds,
        selectedNationIds,
        clubEntryMode,
        selectedTeamIds,
        customConfigText,
      }),
    [info, stages, qualifierSpots, berthRecipes, entryRules, seeding, attachedLeagueIds, selectedNationIds, clubEntryMode, selectedTeamIds, customConfigText],
  )
  const activeQualifierCount = useMemo(() => qualifierSpots.filter(hasStartedQualifierSpot).length, [qualifierSpots])
  const stageEntrantCounts = useMemo(
    () =>
      estimateStageEntrantCounts(stages, {
        teamSource: payloadPreview.team_source,
        entryConfig: payloadPreview.entry_config,
        entryRules,
        selectedNationIds,
        selectedTeamIds,
      }),
    [stages, payloadPreview.team_source, payloadPreview.entry_config, entryRules, selectedNationIds, selectedTeamIds],
  )
  const openingEntrantCount = useMemo(() => totalEntrantCount(stageEntrantCounts), [stageEntrantCounts])
  const readinessChecks = useMemo(
    () => [
      {
        label: 'Tournament identity',
        ok: Boolean(cleanText(info.name) && cleanText(info.type) && optionalInteger(info.season)),
        detail: 'Name, type, and season',
      },
      {
        label: 'Team source',
        ok: Boolean(cleanText(info.team_source)),
      },
      {
        label: 'Opening entrants',
        ok: Boolean(openingEntrantCount.count),
        detail: formatEntrantCount(openingEntrantCount.count, openingEntrantCount.source),
      },
      {
        label: 'At least one stage',
        ok: stages.length > 0,
        detail: `${stages.length} stage${stages.length === 1 ? '' : 's'}`,
      },
    ],
    [info.name, info.type, info.season, info.team_source, openingEntrantCount, stages.length],
  )
  const targetSeriesOptions = useMemo(
    () =>
      tournamentSeriesOptions(existingTournaments.data || [], {
        selfName: cleanText(info.name) || 'this tournament',
        selfAbbreviation: cleanText(info.abbreviation),
      }),
    [existingTournaments.data, info.name, info.abbreviation],
  )

  function targetTournamentLabel(spot) {
    return berthTargetLabel(spot, targetSeriesOptions)
  }

  useEffect(() => {
    const timer = globalThis.setTimeout(() => {
      writeAuthoringDraft(DRAFT_STORAGE_KEY, {
        info,
        stages,
        qualifierSpots,
        berthRecipes,
        entryRules,
        seeding,
        attachedLeagueIds,
        selectedNationIds,
        clubEntryMode,
        selectedTeamIds,
        customConfigText,
        csvText,
      })
    }, 500)
    return () => globalThis.clearTimeout(timer)
  }, [info, stages, qualifierSpots, berthRecipes, entryRules, seeding, attachedLeagueIds, selectedNationIds, clubEntryMode, selectedTeamIds, customConfigText, csvText])

  useEffect(() => {
    if (!cloneFrom || !cloneTemplate.data || cloneApplied.current) return
    cloneApplied.current = true
    const draft = formFromTournamentCloneTemplate(cloneTemplate.data)
    setInfo((current) => {
      const next = { ...current, ...draft.info }
      if (!Array.isArray(next.host_sites)) next.host_sites = []
      const lockedSource = lockedTeamSourceForType(next.type)
      return lockedSource ? { ...next, team_source: lockedSource } : next
    })
    setStages((draft.stages.length ? draft.stages : [createStage(0)]).map((stage) => normalizeStage(stage)))
    setQualifierSpots(draft.qualifierSpots)
    setBerthRecipes(draft.berthRecipes)
    setEntryRules(draft.entryRules.length ? draft.entryRules : [createEntryRule()])
    setSelectedNationIds(draft.selectedNationIds)
    setSeeding(draft.seeding)
    setAttachedLeagueIds(draft.attachedLeagueIds)
    setClubEntryMode(draft.clubEntryMode)
    setSelectedTeamIds(draft.selectedTeamIds)
    setCustomConfigText(draft.customConfigText)
    setCloneReady(true)
  }, [cloneFrom, cloneTemplate.data])

  function updateInfo(field, value) {
    setInfo((current) => {
      const next = { ...current, [field]: value }
      if (field === 'type') {
        const lockedSource = lockedTeamSourceForType(value)
        if (lockedSource) {
          next.team_source = lockedSource
        }
        if (isGacType(value)) {
          next.league_id = ''
          if (!cleanText(next.name)) {
            next.name = 'Global Assembly of Champions'
          }
        } else if (allowsMultiLeagueClubEntrants(value)) {
          next.league_id = ''
        }
        const recurrence = defaultRecurrenceForType(value)
        if (recurrence) {
          next.is_recurring = recurrence.is_recurring
          next.recurrence_years = recurrence.recurrence_years
        }
      }
      return next
    })
    if (field === 'type' && !allowsMultiLeagueClubEntrants(value)) {
      setAttachedLeagueIds([])
    }
  }

  function toggleAttachedLeague(leagueId, checked) {
    const id = String(leagueId)
    setAttachedLeagueIds((current) => {
      if (checked) {
        return current.includes(id) ? current : [...current, id]
      }
      return current.filter((entry) => entry !== id)
    })
    setEntryRules((current) =>
      current.map((rule) => (String(rule.league_id) === id && !checked ? { ...rule, league_id: '', scope_id: '' } : rule)),
    )
  }

  function attachAmericasLeagues() {
    if (!americasLeagueIds.length) {
      return
    }
    setAttachedLeagueIds((current) => [...new Set([...current, ...americasLeagueIds])])
  }

  function addStage() {
    setStages((current) => [...current, createStage(current.length)])
  }

  function applyStageReorderResult(next) {
    setStages(next.stages)
    setQualifierSpots(next.qualifierSpots)
    setBerthRecipes(next.berthRecipes)
    updateInfo('host_sites', next.hostSites)
  }

  function applyStageReorder(fromIndex, toIndex) {
    applyStageReorderResult(
      reorderStages(stages, fromIndex, toIndex, {
        qualifierSpots,
        berthRecipes,
        hostSites: info.host_sites,
      }),
    )
  }

  function updateStage(stageId, field, value) {
    setStages((current) =>
      current.map((stage) => {
        if (stage.id !== stageId) {
          return stage
        }
        if (field === 'format') {
          return {
            ...stage,
            format: value,
            config_fields: defaultConfigFields(value),
            config_extra: {},
          }
        }
        return { ...stage, [field]: value }
      }),
    )
  }

  function updateStageConfigField(stageId, field, value) {
    setStages((current) =>
      current.map((stage) =>
        stage.id === stageId
          ? {
              ...stage,
              config_fields: {
                ...(stage.config_fields || defaultConfigFields(stage.format)),
                [field]: value,
              },
            }
          : stage,
      ),
    )
  }

  function addStageRoundBestOf(stageId) {
    setStages((current) =>
      current.map((stage) => {
        if (stage.id !== stageId) {
          return stage
        }
        const fields = stage.config_fields || defaultConfigFields(stage.format)
        return {
          ...stage,
          config_fields: {
            ...fields,
            round_best_of: [...(fields.round_best_of || []), { round: '', games: '' }],
          },
        }
      }),
    )
  }

  function updateStageRoundBestOf(stageId, index, field, value) {
    setStages((current) =>
      current.map((stage) => {
        if (stage.id !== stageId) {
          return stage
        }
        const fields = stage.config_fields || defaultConfigFields(stage.format)
        const roundBestOf = [...(fields.round_best_of || [])]
        roundBestOf[index] = { ...roundBestOf[index], [field]: value }
        return {
          ...stage,
          config_fields: {
            ...fields,
            round_best_of: roundBestOf,
          },
        }
      }),
    )
  }

  function removeStageRoundBestOf(stageId, index) {
    setStages((current) =>
      current.map((stage) => {
        if (stage.id !== stageId) {
          return stage
        }
        const fields = stage.config_fields || defaultConfigFields(stage.format)
        return {
          ...stage,
          config_fields: {
            ...fields,
            round_best_of: (fields.round_best_of || []).filter((_, rowIndex) => rowIndex !== index),
          },
        }
      }),
    )
  }

  function removeStage(stageId) {
    setStages((current) => (current.length > 1 ? current.filter((stage) => stage.id !== stageId) : current))
  }

  function addGroup(stageId) {
    setStages((current) =>
      current.map((stage) =>
        stage.id === stageId
          ? {
              ...stage,
              groups: [...stage.groups, createGroup(`Group ${String.fromCharCode(65 + stage.groups.length)}`)],
            }
          : stage,
      ),
    )
  }

  function updateGroup(stageId, groupId, value) {
    setStages((current) =>
      current.map((stage) =>
        stage.id === stageId
          ? {
              ...stage,
              groups: stage.groups.map((group) => (group.id === groupId ? { ...group, name: value } : group)),
            }
          : stage,
      ),
    )
  }

  function removeGroup(stageId, groupId) {
    setStages((current) =>
      current.map((stage) =>
        stage.id === stageId ? { ...stage, groups: stage.groups.filter((group) => group.id !== groupId) } : stage,
      ),
    )
  }

  function addAdvancementRule(stageId) {
    setStages((current) =>
      current.map((stage) =>
        stage.id === stageId
          ? {
              ...stage,
              advancement_rules: [...stage.advancement_rules, createAdvancementRule()],
            }
          : stage,
      ),
    )
  }

  function updateAdvancementRule(stageId, ruleId, field, value) {
    setStages((current) =>
      current.map((stage) =>
        stage.id === stageId
          ? {
              ...stage,
              advancement_rules: stage.advancement_rules.map((rule) =>
                rule.id === ruleId ? { ...rule, [field]: value } : rule,
              ),
            }
          : stage,
      ),
    )
  }

  function removeAdvancementRule(stageId, ruleId) {
    setStages((current) =>
      current.map((stage) =>
        stage.id === stageId
          ? {
              ...stage,
              advancement_rules: stage.advancement_rules.filter((rule) => rule.id !== ruleId),
            }
          : stage,
      ),
    )
  }

  function addQualifierSpot() {
    setQualifierSpots((current) => [...current, createQualifierSpot()])
  }

  function updateQualifierSpot(spotId, field, value) {
    setQualifierSpots((current) => current.map((spot) => (spot.id === spotId ? { ...spot, [field]: value } : spot)))
  }

  function removeQualifierSpot(spotId) {
    setQualifierSpots((current) => current.filter((spot) => spot.id !== spotId))
  }

  function addEntryRule() {
    setEntryRules((current) => [...current, createEntryRule()])
  }

  function updateEntryRule(ruleId, field, value) {
    setEntryRules((current) =>
      current.map((rule) => {
        if (rule.id !== ruleId) {
          return rule
        }
        if (field === 'scope' && value === 'league') {
          return { ...rule, scope: value, scope_id: '' }
        }
        return { ...rule, [field]: value }
      }),
    )
  }

  function removeEntryRule(ruleId) {
    setEntryRules((current) => (current.length > 1 ? current.filter((rule) => rule.id !== ruleId) : current))
  }

  function updateSeeding(field, value) {
    setSeeding((current) => ({ ...current, [field]: value }))
  }

  function resetFormFields() {
    const defaultInfo = createDefaultInfo()
    setInfo(defaultInfo)
    setStages([createStage(0)])
    setQualifierSpots([])
    setBerthRecipes([])
    setEntryRules([createEntryRule()])
    setSelectedNationIds([])
    setSeeding(createDefaultSeeding())
    setAttachedLeagueIds([])
    setClubEntryMode(clubEntryModeFromConfig(null, defaultInfo.type))
    setSelectedTeamIds([])
    setCustomConfigText('{}')
    setCsvText('')
    clearAuthoringDraft(DRAFT_STORAGE_KEY)
  }

  async function handleCreateTournament(event) {
    event.preventDefault()
    const validationError = validateTournamentForm({
      info,
      stages,
      qualifierSpots,
      berthRecipes,
      entryRules,
      seeding,
      attachedLeagueIds,
      selectedNationIds,
      clubEntryMode,
      selectedTeamIds,
      customConfigText,
    })
    if (validationError) {
      setNotice({
        tone: 'error',
        title: 'Tournament payload needs attention',
        message: validationError,
      })
      return
    }

    setNotice(null)

    try {
      const created = await createTournamentAction.execute(payloadPreview)
      if (created?.id) {
        resetFormFields()
        navigate(`/tournaments/${created.id}`, { state: { authoringNext: 'tournament' } })
        return
      }
      setNotice({
        tone: 'error',
        title: 'Tournament creation failed',
        message: 'The server did not return a tournament id.',
      })
    } catch (error) {
      setNotice({
        tone: 'error',
        title: 'Tournament creation failed',
        message: error.message || 'The server rejected the tournament payload.',
      })
    }
  }

  async function handleImportTournament() {
    if (!cleanText(csvText)) {
      setNotice({
        tone: 'error',
        title: 'CSV import is empty',
        message: 'Paste the tournament CSV text before running the import.',
      })
      return
    }

    setNotice(null)

    try {
      const created = await importTournamentAction.execute({ csv_text: csvText })
      if (created?.id) {
        resetFormFields()
        navigate(`/tournaments/${created.id}`, { state: { authoringNext: 'tournament' } })
        return
      }
      setNotice({
        tone: 'error',
        title: 'Tournament import failed',
        message: 'The server did not return a tournament id.',
      })
    } catch (error) {
      setNotice({
        tone: 'error',
        title: 'Tournament import failed',
        message: error.message || 'The server rejected the pasted CSV payload.',
      })
    }
  }

  if (cloneFrom && cloneTemplate.error) {
    return <ErrorState error={cloneTemplate.error} onRetry={cloneTemplate.reload} />
  }

  if (cloneFrom && (!cloneReady || cloneTemplate.loading)) {
    return <LoadingState label="Loading tournament clone..." />
  }

  return (
    <AuthoringErrorBoundary>
      <AuthoringDensity>
      <div className="space-y-4">
      <PageHeader
        eyebrow="Editing"
        title="Tournament"
        subtitle="Define tournament metadata, stage flow, and optional downstream berths this event awards to other tournaments."
        meta={[
          { label: 'Sections', value: String(sections.length), tone: 'accent' },
          { label: 'Stages', value: String(stages.length) },
          { label: 'Downstream Berths', value: String(activeQualifierCount), tone: activeQualifierCount ? 'success' : 'default' },
        ]}
        actions={
          <>
            <HelpPanel
              title="Three different things — don't mix them up"
              summary="Entries = who plays here. Advancement rules = who moves between your stages. Downstream berths = slots this tournament awards elsewhere."
            >
              <HelpList
                items={[
                  'Tournament entrants (entries): which teams are IN this tournament. For club tournaments, use the Club Entrants section (standings rules, all-clubs draw, or manual team pick). For national tournaments, use National Entrants.',
                  'Stage advancement rules: how teams move from one stage to the next inside THIS tournament (e.g. top 2 from Group A → knockout stage). Configure these inside each stage.',
                  'Downstream berths: slots in OTHER tournaments that this event fills when it finishes. This does NOT decide who enters this tournament.',
                  '1. Tournament Info — name, type, season, and calendar position.',
                  '2. Club or national entrants — standings, all clubs, or a manual pick.',
                  '3. Stages — one stage per part of the event.',
                  '4. Stage advancement — rules that feed a later stage inside this tournament.',
                  '5. Downstream berths — optional slots this tournament awards elsewhere.',
                ]}
              />
              <HelpCallout title="Target tournaments are data-driven">
                Downstream berths point at a specific tournament in the database, or at a tournament to be created later in the same season. The sim only assembles entries when that target tournament exists.
              </HelpCallout>
              <ExampleBlock title="Example — World Baseball Classic">
                {`Entrants: national teams assigned at sim time (team_ids in pool config).
Stage 1 → Stage 2: advancement rule — top_n, 2 spots from each pool → knockout bracket.
Downstream berth: tournament_winner, 1 spot → target = Global Amateur Championship (shown on the Tournaments page).`}
              </ExampleBlock>
            </HelpPanel>
            <HelpPanel
              title="Quick start — when is manual input required?"
              summary="Required fields are marked in each section. Everything else can stay blank or at defaults until you need it."
            >
              <HelpText>
                You have two paths: fill the form section-by-section and click <span className="font-semibold text-ink">Create tournament</span>, or
                paste a four-section CSV and click <span className="font-semibold text-ink">Import CSV</span>. Both hit the same backend.
              </HelpText>
              <HelpList
                items={[
                  'Required: tournament name, type, season, and at least one stage with name + format.',
                  'Required for multi-stage events: advancement rules (inside Stages) linking an earlier stage to a later stage number.',
                  'Optional: logo path, recurring settings, groups (pool play / Swiss), downstream berths, CSV import.',
                  'Playoff types: league + entrant rules required — sim resolves teams from league standings when that event starts.',
                  'Stage settings are typed fields per format. No raw stage JSON on this form.',
                ]}
              />
              <HelpCallout title="Common mistake">
                Stage numbers in advancement rules refer to position in your stage list (1 = first stage). If you add or remove stages,
                update every <span className="font-semibold text-ink">To Stage</span> reference. Advancement rules are not downstream berths — they only move teams between stages in this tournament.
              </HelpCallout>
            </HelpPanel>
            <Link
              to="/tournaments"
              className="inline-flex border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
            >
              View tournaments
            </Link>
            <ActionButton
              type="submit"
              form="create-tournament-form"
              tone="accent"
              disabled={createTournamentAction.loading || importTournamentAction.loading}
            >
              {createTournamentAction.loading ? 'Creating...' : 'Create tournament'}
            </ActionButton>
          </>
        }
      />

      <SectionNavigator sections={visibleSections} />

      {cloneFrom && cloneReady ? (
        <StatusBanner
          tone="info"
          title="Cloned draft"
          message={`${cloneTemplate.data?.name || 'This tournament'} is loaded as a new event. Change the name, abbreviation, and season before you save. Save creates a new tournament id and leaves the source edition's entries, games, and results in place.`}
        />
      ) : null}

      {draftRestored ? (
        <StatusBanner
          tone="info"
          title="Draft restored"
          message="Your last tournament draft was loaded from this browser. Changes autosave locally every few seconds."
        />
      ) : null}

      {notice ? (
        <StatusBanner tone={notice.tone} title={notice.title} message={notice.message} />
      ) : null}

      <AuthoringPageGrid>
        <form id="create-tournament-form" onSubmit={handleCreateTournament} className="min-w-0 space-y-6">
          <Panel title="Editor" subtitle="Quick counts for the tournament payload you are shaping.">
            <StatPillGrid>
              <StatPill
                label="Opening Teams"
                value={formatEntrantCount(openingEntrantCount.count, openingEntrantCount.source)}
                tone={openingEntrantCount.count ? 'success' : 'default'}
              />
              <StatPill label="Stages" value={String(stages.length)} />
              <StatPill
                label="Advancement Rules"
                value={String(stages.reduce((count, stage) => count + stage.advancement_rules.filter(hasStartedAdvancementRule).length, 0))}
              />
              <StatPill label="Downstream Berths" value={String(activeQualifierCount)} tone={activeQualifierCount ? 'success' : 'default'} />
            </StatPillGrid>
          </Panel>

          <div id="tournament-info">
            <Panel title="Tournament Info" subtitle="Identity, prestige (1–10), and calendar placement. Name, type, and season are required to save.">
              <HelpPanel title="What belongs here?" summary="Top-level metadata shown in the tournament hub and used when scheduling sim events.">
                <HelpFieldGuide
                  fields={[
                    { label: 'Name', required: true, description: 'Display name for the event.', example: 'World Club Championship' },
                    { label: 'Prestige', required: false, description: '1–10 importance. Scales Elo K-factor and Legacy placement pots (default 5).', example: '8' },
                    { label: 'Type', required: true, description: 'international, postseason, or league_cup — drives how the sim treats entries.', example: 'international' },
                    { label: 'Season', required: true, description: 'Calendar year the tournament runs in.', example: '2026' },
                    { label: 'Calendar position', required: false, description: 'Which slot on the year list the new event occupies. Default is immediately before the league.', example: '3rd, after World Cup before League' },
                    { label: 'Status', required: false, description: 'upcoming, active, or complete. New events usually start as upcoming.', example: 'upcoming' },
                    { label: 'Logo path', required: false, description: 'Optional asset override. Leave blank to auto-resolve from the name.', example: 'logos/tournaments/wbc.png' },
                    { label: 'League', required: false, description: 'Required when type is postseason — associates the tournament with a league. Pair with League Entrants rules to define who is invited from standings.', example: 'Major League Baseball' },
                    { label: 'Recurring + interval', required: false, description: 'Turn on recurring only when the event repeats every N years; then recurrence years becomes required.', example: '4' },
                  ]}
                />
              </HelpPanel>

              <FieldGrid className="mt-3">
                <Field label="Tournament Name" hint="Required">
                  <TextInput
                    value={info.name}
                    onChange={(event) => updateInfo('name', event.target.value)}
                    placeholder="World Club Championship"
                  />
                </Field>
                <Field
                  label="Abbreviation"
                  hint="Short code"
                  tip="Shown in the tournament directory and used for logo autofill (e.g. WC, OLY, WWF)."
                >
                  <TextInput
                    value={info.abbreviation || ''}
                    onChange={(event) => updateInfo('abbreviation', event.target.value)}
                    placeholder="WC"
                  />
                </Field>
                <Field
                  label="Prestige"
                  hint="1–10"
                  tip="How important the event is. Higher prestige scales Elo swings and Legacy placement pots (default 5)."
                >
                  <SelectInput value={info.prestige ?? '5'} onChange={(event) => updateInfo('prestige', event.target.value)}>
                    {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((value) => (
                      <option key={value} value={String(value)}>
                        {value}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
                <Field
                  label="Tournament Type"
                  hint="Required"
                  tip="International, postseason, or league cup — drives who can enter and how the sim schedules the event."
                >
                  <SelectInput value={info.type} onChange={(event) => updateInfo('type', event.target.value)}>
                    {tournamentTypeOptions.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
                <Field
                  label="Team Source"
                  hint={
                    isTeamSourceLocked(info.type)
                      ? teamSourceLockHint(info.type)
                      : 'Required — clubs or nations'
                  }
                  tip={
                    isTeamSourceLocked(info.type)
                      ? teamSourceLockHint(info.type)
                      : 'Club teams come from leagues. National teams come from nations (World Baseball Classic-style or friendlies).'
                  }
                >
                  <SelectInput
                    value={info.team_source}
                    disabled={isTeamSourceLocked(info.type)}
                    onChange={(event) => updateInfo('team_source', event.target.value)}
                  >
                    {teamSourceOptions.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
                <Field
                  label="Age band"
                  hint="U18 / U21 or senior"
                  tip="Youth bands are U18 and U21 only. Leave open for a senior event. There is no U15."
                >
                  <SelectInput
                    value={info.age_band || ''}
                    onChange={(event) => updateInfo('age_band', event.target.value)}
                  >
                    {YOUTH_AGE_BANDS.map((option) => (
                      <option key={option.value || 'open'} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
                <Field
                  label="Youth template"
                  hint="Optional starter"
                  tip="Fills a national U18 or U21 draft you can still edit. No U15 template."
                >
                  <SelectInput
                    value=""
                    onChange={(event) => {
                      const template = YOUTH_TOURNAMENT_TEMPLATES.find((item) => item.id === event.target.value)
                      setInfo((current) => applyYouthTemplate(current, template || null))
                    }}
                  >
                    <option value="">Choose a template</option>
                    {YOUTH_TOURNAMENT_TEMPLATES.map((template) => (
                      <option key={template.id} value={template.id}>
                        {template.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
                <Field label="Season" hint="Required" tip="Calendar year this edition runs in.">
                  <TextInput
                    type="number"
                    min="1900"
                    value={info.season}
                    onChange={(event) => updateInfo('season', event.target.value)}
                    placeholder="2026"
                  />
                </Field>
                <Field
                  label="Calendar position"
                  hint="Where it sits on the year list"
                  tip="Pick the slot on the season calendar. Default places the event immediately before league play."
                >
                  <SelectInput
                    value={resolveCalendarPositionValue(info.insert_after_schedule_id, calendarRows)}
                    onChange={(event) => updateInfo('insert_after_schedule_id', event.target.value)}
                  >
                    {calendarPositionOptions(calendarRows).map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
                <Field
                  label="Tournament Status"
                  tip="Upcoming = not started (usual for new events). Active = in progress. Complete = finished for this season."
                >
                  <SelectInput value={info.status} onChange={(event) => updateInfo('status', event.target.value)}>
                    {tournamentStatusOptions.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
                <Field
                  label="Logo Path"
                  hint="Optional — auto-resolved if blank"
                  tip="Leave blank to auto-pick from the tournament name under logos/tournaments. Set a path only to force a specific asset."
                >
                  <LogoPathAutofillField
                    folder="tournaments"
                    name={info.name}
                    nickOrAbbr={info.abbreviation || ''}
                    logoPath={info.logo_path}
                    onLogoPathChange={(value) => updateInfo('logo_path', value)}
                    placeholder="logos/tournaments/world-club-championship.png"
                  />
                </Field>
              </FieldGrid>

              <div className="mt-4 space-y-4">
                <ToggleField
                  label="Recurring event"
                  hint="Repeats on a fixed cadence across seasons."
                  tip="Turn on for events that return every N years (World Baseball Classic every 4, yearly cups every 1)."
                  checked={info.is_recurring}
                  onChange={(value) => {
                    updateInfo('is_recurring', value)
                    if (value && !optionalInteger(info.recurrence_years)) {
                      updateInfo('recurrence_years', '1')
                    }
                  }}
                />
                <Field
                  label="Cadence (years)"
                  hint={info.is_recurring ? 'Required — 1 = every year' : 'Turn on Recurring event to edit'}
                  tip="Years between editions. 1 = every season; 4 = every four seasons."
                >
                  <TextInput
                    type="number"
                    min="1"
                    value={info.recurrence_years}
                    disabled={!info.is_recurring}
                    onChange={(event) => updateInfo('recurrence_years', event.target.value)}
                    placeholder="4"
                  />
                </Field>
              </div>
            </Panel>
          </div>

          <TournamentRulePackSection info={info} onUpdate={updateInfo} inheritedPack={inheritedPack} />

          <div id="tournament-host">
            <Panel
              title="Host sites"
              subtitle="Optional co-hosts for this edition. Tag a stage so groups and knockout stay in one city."
            >
              <TournamentHostFields
                hostSites={info.host_sites}
                hostPool={[]}
                stages={stages}
                usesHomeBallparks={false}
                conflictWarning={null}
                isRecurring={info.is_recurring}
                hostRecurrence={info.host_recurrence}
                abbreviation={info.abbreviation}
                onHostSitesChange={(sites) => updateInfo('host_sites', sites)}
                onHostRecurrenceChange={(mode) => updateInfo('host_recurrence', mode)}
              />
            </Panel>
          </div>

          {isNationalSourced(info) ? (
            <NationalEntrantsPanel
              id="tournament-national-entrants"
              nations={nations.data || []}
              selectedNationIds={selectedNationIds}
              onChange={setSelectedNationIds}
            />
          ) : null}

          {isClubSourced(info) && !isGacType(info.type) ? (
            <ClubEntrantsPanel
              id="tournament-entry-rules"
              tournamentType={info.type}
              mode={clubEntryMode}
              onModeChange={setClubEntryMode}
              leagues={leagues.data || []}
              teams={teams.data || []}
              leagueId={info.league_id}
              attachedLeagueIds={attachedLeagueIds}
              onToggleAttachedLeague={toggleAttachedLeague}
              entryRules={entryRules}
              onAddEntryRule={addEntryRule}
              onUpdateEntryRule={updateEntryRule}
              onRemoveEntryRule={removeEntryRule}
              seeding={seeding}
              onUpdateSeeding={updateSeeding}
              selectedTeamIds={selectedTeamIds}
              onChangeSelectedTeamIds={setSelectedTeamIds}
              customConfigText={customConfigText}
              onCustomConfigTextChange={setCustomConfigText}
              leagueStructure={leagueStructure.data}
              leagueStructureLoading={leagueStructure.loading}
              isMultiLeague={isMultiLeague}
              attachedLeagues={attachedLeagues}
              onAttachAmericasLeagues={americasLeagueIds.length ? attachAmericasLeagues : undefined}
              onLeagueIdChange={(value) => updateInfo('league_id', value)}
            />
          ) : null}

          {isGacType(info.type) ? (
            <Panel
              id="tournament-entry-rules"
              title="GAC Entrants"
              subtitle="Club championship field is filled from inbound berths, not standings rules."
            >
              <HelpPanel
                title="How GAC entrants are filled"
                summary="The field comes from inbound berths, not standings rules on this form."
              >
                <HelpText>
                  Creating a GAC auto-wires <span className="text-ink">tournament_winner</span> +{' '}
                  <span className="text-ink">league_at_large</span> berths from each Postseason I playoff in the same
                  season. GAC stays its own calendar row, separate from league playoffs.
                </HelpText>
              </HelpPanel>
            </Panel>
          ) : null}

          <div id="tournament-stages">
            <Panel
              title="Stages"
              subtitle="Each stage is one part of the event (pools, bracket, etc.). Order matters — stage 1 runs before stage 2."
              action={
                <div className="flex flex-wrap items-center gap-2">
                  <div className="inline-flex border border-rule">
                    <ActionButton
                      type="button"
                      className={stageEditorMode === 'list' ? 'bg-paper-deep' : ''}
                      onClick={() => setStageEditorMode('list')}
                    >
                      List
                    </ActionButton>
                    <ActionButton
                      type="button"
                      className={stageEditorMode === 'visual' ? 'bg-paper-deep' : ''}
                      onClick={() => setStageEditorMode('visual')}
                    >
                      Visual
                    </ActionButton>
                  </div>
                  {stageEditorMode === 'list' ? (
                    <ActionButton type="button" onClick={addStage}>
                      Add stage
                    </ActionButton>
                  ) : null}
                </div>
              }
            >
              <HelpPanel
                title="Stage authoring guide"
                summary="Pool / Swiss race / Bracket primary flows — Advanced holds the rest. Wire advancement between stages."
              >
                <HelpText>
                  Stages run in list order. Format picks the engine; stage settings show a short primary strip then Advanced.
                  List and Visual edit the same payload. Groups are required for pool and Swiss formats.
                </HelpText>
                <HelpFieldGuide
                  fields={[
                    {
                      label: 'Stage name + format',
                      required: true,
                      description:
                        'Pool play (full RR), Swiss race (wins/losses), Swiss fixed rounds, or elim brackets. Best-of series is standalone.',
                      example: 'Group Stage / pool_play',
                    },
                    {
                      label: 'Stage settings',
                      required: true,
                      description:
                        'Primary decisions first; Advanced keeps redraw, tiebreakers, placement, home/series, per-round best-of.',
                      example: '4 wins / 4 losses · Best of 7',
                    },
                    {
                      label: 'Groups + advancement',
                      required: false,
                      description:
                        'Named groups for pool/Swiss. Advancement rules move teams to a later stage number (not GAC berths).',
                      example: 'top_n from Group A → stage 2',
                    },
                  ]}
                />
                <HelpCallout title="Advancement types">
                  {advancementQualifierTypes.map((type) => (
                    <span key={type} className="text-ink">
                      {advancementQualifierTypes.indexOf(type) > 0 ? ', ' : ''}
                      {type}
                    </span>
                  ))}
                  . Use top_n for pools; winner / series_winner for brackets; race_qualified for Swiss race.
                </HelpCallout>
              </HelpPanel>

              {stageEditorMode === 'visual' ? (
                <div className="mt-4">
                  <StageGraphBuilder
                    stages={stages}
                    onStagesChange={setStages}
                    qualifierSpots={qualifierSpots}
                    berthRecipes={berthRecipes}
                    hostSites={info.host_sites}
                    onAuthoringChange={applyStageReorderResult}
                  />
                </div>
              ) : (
              <div className="mt-4 space-y-4">
                {stages.map((stage, stageIndex) => (
                  <StageListCard
                    key={stage.id}
                    title={`Stage ${stageIndex + 1}: ${stage.name?.trim() || 'Untitled'}`}
                    subtitle={`${stageFormatLabel(stage.format)} · order via Up/Down`}
                    actions={
                      <>
                        <StageReorderButtons
                          index={stageIndex}
                          count={stages.length}
                          onMove={applyStageReorder}
                        />
                        <ActionButton type="button" tone="danger" onClick={() => removeStage(stage.id)} disabled={stages.length === 1}>
                          Remove
                        </ActionButton>
                      </>
                    }
                  >
                    <FieldGrid>
                      <Field label="Stage Name">
                        <TextInput
                          value={stage.name}
                          onChange={(event) => updateStage(stage.id, 'name', event.target.value)}
                          placeholder="Knockout Round"
                        />
                      </Field>
                      <Field
                        label="Format"
                        tip="Pool = full RR in groups. Swiss race = wins to advance / losses to eliminate. Swiss (fixed rounds) = secondary. Elim formats = brackets. Best-of series = standalone series."
                      >
                        <SelectInput value={stage.format} onChange={(event) => updateStage(stage.id, 'format', event.target.value)}>
                          {stageFormatOptions.map((option) => (
                            <option key={option.value} value={option.value}>
                              {option.label}
                            </option>
                          ))}
                        </SelectInput>
                      </Field>
                      <Field
                        label="Status"
                        tip="Stage lifecycle for this edition: upcoming → active while games sim → complete when the stage finishes."
                      >
                        <SelectInput value={stage.status} onChange={(event) => updateStage(stage.id, 'status', event.target.value)}>
                          {stageStatusOptions.map((option) => (
                            <option key={option.value} value={option.value}>
                              {option.label}
                            </option>
                          ))}
                        </SelectInput>
                      </Field>
                      <Field
                        label="Current Bracket Round"
                        hint="Optional for active brackets"
                        tip="Only needed once a bracket is live — which round is in progress (1 = first round). Leave blank for new upcoming stages."
                      >
                        <TextInput
                          type="number"
                          min="1"
                          value={stage.current_bracket_round}
                          onChange={(event) => updateStage(stage.id, 'current_bracket_round', event.target.value)}
                          placeholder="1"
                        />
                      </Field>
                    </FieldGrid>

                    <div className="mt-4">
                      <Field label="Stage settings">
                        <StageConfigFields
                          format={stage.format}
                          fields={stage.config_fields || defaultConfigFields(stage.format)}
                          onChange={(field, value) => updateStageConfigField(stage.id, field, value)}
                          onAddRoundBestOf={() => addStageRoundBestOf(stage.id)}
                          onUpdateRoundBestOf={(index, field, value) =>
                            updateStageRoundBestOf(stage.id, index, field, value)
                          }
                          onRemoveRoundBestOf={(index) => removeStageRoundBestOf(stage.id, index)}
                        />
                      </Field>
                    </div>

                    <div className="mt-4 rounded-2xl border border-rule bg-paper-raised p-4">
                      <div className="flex items-center justify-between gap-3 border-b border-rule pb-4">
                        <div>
                          <p className="text-sm font-semibold text-ink">Groups</p>
                          <p className="text-xs text-ink-muted">
                            Required for pool play and Swiss. Names sync into stage config automatically for advancement
                            rules.
                          </p>
                        </div>
                        <ActionButton type="button" onClick={() => addGroup(stage.id)}>
                          Add group
                        </ActionButton>
                      </div>

                      <div className="mt-4 grid gap-3 xl:grid-cols-2">
                        {stage.groups.length ? (
                          stage.groups.map((group, groupIndex) => (
                            <div key={group.id} className="rounded-2xl border border-rule bg-paper p-4">
                              <Field label={`Group ${groupIndex + 1}`}>
                                <TextInput
                                  value={group.name}
                                  onChange={(event) => updateGroup(stage.id, group.id, event.target.value)}
                                  placeholder="Group A"
                                />
                              </Field>
                              <div className="mt-3 flex justify-end">
                                <ActionButton type="button" tone="danger" onClick={() => removeGroup(stage.id, group.id)}>
                                  Remove
                                </ActionButton>
                              </div>
                            </div>
                          ))
                        ) : (
                          <div className="rounded-2xl border border-dashed border-rule bg-paper-deep/40 p-4 text-sm text-ink-muted xl:col-span-2">
                            No groups — correct for bracket stages. Pool play and Swiss need at least one named group.
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="mt-4 rounded-2xl border border-rule bg-paper-raised p-4">
                      <div className="flex items-center justify-between gap-3 border-b border-rule pb-4">
                        <div>
                          <p className="text-sm font-semibold text-ink">Stage Advancement Rules</p>
                          <p className="text-xs text-ink-muted">
                            Move teams between stages inside this tournament. to_stage is the destination stage number. Use ALL GROUPS for top_n from every pool, or pick a specific group name.
                          </p>
                        </div>
                        <ActionButton type="button" onClick={() => addAdvancementRule(stage.id)}>
                          Add rule
                        </ActionButton>
                      </div>

                      <div className="mt-4 space-y-3">
                        {stage.advancement_rules.length ? (
                          stage.advancement_rules.map((rule) => (
                            <div key={rule.id} className="rounded-2xl border border-rule bg-paper p-4">
                              <FieldGrid>
                                <Field
                                  label="From Group"
                                  hint="Required for top_n — pick a group or ALL GROUPS"
                                  tip="Which pool this rule reads. ALL GROUPS applies the same rule to every named group (e.g. top 2 from each)."
                                >
                                  <SelectInput
                                    value={rule.from_group}
                                    onChange={(event) => updateAdvancementRule(stage.id, rule.id, 'from_group', event.target.value)}
                                  >
                                    <option value="">Select group</option>
                                    <option value={ALL_GROUPS_VALUE}>{ALL_GROUPS_VALUE}</option>
                                    {stageGroupNameOptions(stage).map((name) => (
                                      <option key={name} value={name}>
                                        {name}
                                      </option>
                                    ))}
                                  </SelectInput>
                                </Field>
                                <Field
                                  label="Advancement Type"
                                  hint="Required — top_n, rank_n, winner, or series_winner"
                                  tip="top_n / rank_n = standings places from a pool. winner / series_winner = bracket or series victors. Prefer these; unused types like loser are unreliable."
                                >
                                  <SelectInput
                                    value={rule.qualifier_type}
                                    onChange={(event) => updateAdvancementRule(stage.id, rule.id, 'qualifier_type', event.target.value)}
                                  >
                                    <option value="">Select type</option>
                                    {rule.qualifier_type && !advancementQualifierTypes.includes(rule.qualifier_type) ? (
                                      <option value={rule.qualifier_type}>{rule.qualifier_type}</option>
                                    ) : null}
                                    {advancementQualifierTypes.map((type) => (
                                      <option key={type} value={type}>
                                        {type}
                                      </option>
                                    ))}
                                  </SelectInput>
                                </Field>
                                <Field
                                  label="Teams Advancing"
                                  hint="How many teams this rule sends forward"
                                  tip="How many clubs or nations this single rule moves to the destination stage (e.g. 2 = top two from the chosen group)."
                                >
                                  <TextInput
                                    type="number"
                                    min="1"
                                    value={rule.spots}
                                    onChange={(event) => updateAdvancementRule(stage.id, rule.id, 'spots', event.target.value)}
                                    placeholder="2"
                                  />
                                </Field>
                                <Field
                                  label="To Stage"
                                  hint="Required — stage number"
                                  tip="Destination stage number inside this tournament (1 = first stage). Must match an existing stage’s order."
                                >
                                  <TextInput
                                    type="number"
                                    min="1"
                                    value={rule.to_stage}
                                    onChange={(event) => updateAdvancementRule(stage.id, rule.id, 'to_stage', event.target.value)}
                                    placeholder="2"
                                  />
                                </Field>
                                <Field
                                  label="To Group"
                                  hint="Optional — target group in later stage, or ALL GROUPS"
                                  tip="Optional pool name in the destination stage. Use when the next stage has groups; leave None for a single bracket field."
                                >
                                  <SelectInput
                                    value={rule.to_group}
                                    onChange={(event) => updateAdvancementRule(stage.id, rule.id, 'to_group', event.target.value)}
                                  >
                                    <option value="">None</option>
                                    <option value={ALL_GROUPS_VALUE}>{ALL_GROUPS_VALUE}</option>
                                    {destinationStageGroupNameOptions(stages, rule.to_stage).map((name) => (
                                      <option key={name} value={name}>
                                        {name}
                                      </option>
                                    ))}
                                  </SelectInput>
                                </Field>
                              </FieldGrid>
                              <div className="mt-3 flex justify-end">
                                <ActionButton type="button" tone="danger" onClick={() => removeAdvancementRule(stage.id, rule.id)}>
                                  Remove
                                </ActionButton>
                              </div>
                            </div>
                          ))
                        ) : (
                          <div className="rounded-2xl border border-dashed border-rule bg-paper-deep/40 p-4 text-sm text-ink-muted">
                            No advancement rules yet. Fine for single-stage events. Add rules when stage 1 results should feed stage 2 (e.g. top 2 per pool).
                          </div>
                        )}
                      </div>
                    </div>
                  </StageListCard>
                ))}
              </div>
              )}
            </Panel>
          </div>

          <div id="tournament-qualifiers">
            <Panel
              title="Berth recipes"
              subtitle="Author a rule once. The next edition copies the recipe and stays empty until the source finishes."
              followExpandAll={false}
              defaultExpanded={false}
            >
              <BerthRecipesEditor
                recipes={berthRecipes}
                stages={stages}
                seriesOptions={targetSeriesOptions}
                leagues={leagues.data || []}
                onChange={setBerthRecipes}
                onAdd={() => setBerthRecipes((current) => [...current, createBerthRecipe(nextId('recipe'))])}
                onRemove={(index) => setBerthRecipes((current) => current.filter((_, recipeIndex) => recipeIndex !== index))}
              />
            </Panel>
            <Panel
              title="Downstream Berths This Tournament Awards"
              subtitle="Each row sends winners from this event into another tournament when it finishes. Does not choose who enters this tournament."
              followExpandAll={false}
              defaultExpanded={false}
              action={
                <ActionButton type="button" onClick={addQualifierSpot}>
                  Add downstream berth
                </ActionButton>
              }
            >
              <HelpPanel title="What is a downstream berth?" summary="A promise that this tournament's result will earn a slot elsewhere. Skip unless you need that link.">
                <HelpCallout tone="accent" title="This edition or next edition">
                  Pick a tournament series (including this event) and whether the berth feeds{' '}
                  <span className="text-ink">this edition</span> or the <span className="text-ink">next edition</span>.
                  You do not type a year — next edition waits until that event is created (recurrence or manual).
                </HelpCallout>
                <HelpText>
                  Each row creates a <span className="text-ink">QualifierSpot</span> record tied to this tournament as the source.
                  When this event completes, the sim resolves the team from the berth type (e.g. champion), or you assign it manually on the Tournaments page.
                </HelpText>
                <HelpCallout tone="warning" title="This is NOT who qualifies into this tournament">
                  If you want to define who plays in THIS event, use <span className="text-ink">team_ids</span> in pool-play config at sim time.
                  Downstream berths only describe where winners go afterward.
                </HelpCallout>
                <HelpFieldGuide
                  fields={[
                    { label: 'Destination tournament', required: false, description: 'Series to feed, including this tournament. Next edition is used for “winner returns next year.”', example: 'This tournament' },
                    { label: 'Edition', required: false, description: 'This edition (default) or Next edition. No year field. A less-frequent source covers destination editions until it plays again (biennial → two yearly destinations).', example: 'Next edition' },
                    { label: 'Berth type', required: false, description: 'Required only when adding a berth row. tournament_winner is the usual choice for a single champion berth.', example: 'tournament_winner' },
                    { label: 'Spots', required: false, description: 'Required only when adding a berth row. How many teams this result can place into the target tournament.', example: '1' },
                    { label: 'Notes', required: false, description: 'Authoring reminder only — shown on the Tournaments page, not parsed by sim.', example: 'Champion earns automatic berth' },
                  ]}
                />
                <ExampleBlock title="Demo — WBC champion → championship berth">
                  {JSON.stringify({ target_tournament_id: 2, qualifier_type: 'tournament_winner', spots: 1, notes: 'WBC champion earns an automatic berth.' }, null, 2)}
                </ExampleBlock>
                <HelpCallout tone="warning" title="Berths are optional">
                  Skip this section entirely for standalone events. If you add a row, fill in target, berth type, and spots — partially filled rows fail validation.
                </HelpCallout>
                <HelpText>
                  Supported berth types: {downstreamQualifierTypes.join(', ')}. Teams are resolved after this tournament finishes, or assigned manually when type is user_assigned.
                </HelpText>
              </HelpPanel>

              <div className="mt-4 space-y-4">
                {qualifierSpots.length ? (
                  qualifierSpots.map((spot, spotIndex) => (
                  <div key={spot.id} className="border border-rule bg-paper-deep p-4">
                    <div className="flex items-center justify-between gap-3 border-b border-rule pb-4">
                      <div>
                        <p className="text-sm font-semibold text-ink">Downstream Berth {spotIndex + 1}</p>
                        <p className="text-xs text-link">Feeds into → {targetTournamentLabel(spot)}</p>
                        <p className="mt-1 text-xs text-ink-faint">Filled when this event finishes — not an entrant slot for this tournament.</p>
                      </div>
                      <ActionButton type="button" tone="danger" onClick={() => removeQualifierSpot(spot.id)}>
                        Remove
                      </ActionButton>
                    </div>

                    <FieldGrid className="mt-3">
                      <Field
                        label="Destination tournament"
                        hint="Series this result feeds"
                        tip="Which tournament series earns a slot from this event’s finishers — this series or another."
                      >
                        <SelectInput
                          value={spot.target_series_key || TARGET_TOURNAMENT_SELF}
                          onChange={(event) => updateQualifierSpot(spot.id, 'target_series_key', event.target.value)}
                        >
                          {targetSeriesOptions.map((option) => (
                            <option key={option.value} value={option.value}>
                              {option.label}
                            </option>
                          ))}
                        </SelectInput>
                      </Field>
                      <Field
                        label="Edition"
                        hint="This or next destination edition"
                        tip="This edition fills the destination happening in the same year. Next edition covers the destination until this event plays again."
                      >
                        <SelectInput
                          value={spot.edition || BERTH_EDITION_THIS}
                          onChange={(event) => updateQualifierSpot(spot.id, 'edition', event.target.value)}
                        >
                          <option value={BERTH_EDITION_THIS}>This edition</option>
                          <option value={BERTH_EDITION_NEXT}>Next edition</option>
                        </SelectInput>
                      </Field>
                      <Field
                        label="Berth Type"
                        hint="Usually tournament_winner"
                        tip="Which finishers earn the slot. tournament_winner is the usual single champion berth."
                      >
                        <SelectInput
                          value={spot.qualifier_type}
                          onChange={(event) => updateQualifierSpot(spot.id, 'qualifier_type', event.target.value)}
                        >
                          <option value="">Select type</option>
                          {spot.qualifier_type && !downstreamQualifierTypes.includes(spot.qualifier_type) ? (
                            <option value={spot.qualifier_type}>{spot.qualifier_type}</option>
                          ) : null}
                          {downstreamQualifierTypes.map((type) => (
                            <option key={type} value={type}>
                              {type}
                            </option>
                          ))}
                        </SelectInput>
                      </Field>
                      <Field
                        label="Spots"
                        hint="How many teams placed"
                        tip="How many clubs or nations this berth places into the destination tournament."
                      >
                        <TextInput
                          type="number"
                          min="1"
                          value={spot.spots}
                          onChange={(event) => updateQualifierSpot(spot.id, 'spots', event.target.value)}
                          placeholder="1"
                        />
                      </Field>
                      <Field label="Notes" className="col-span-full">
                        <TextAreaInput
                          rows={3}
                          value={spot.notes}
                          onChange={(event) => updateQualifierSpot(spot.id, 'notes', event.target.value)}
                          placeholder="Champion earns automatic berth in target tournament."
                        />
                      </Field>
                    </FieldGrid>
                  </div>
                  ))
                ) : (
                  <div className="border border-dashed border-rule-strong bg-paper-deep/40 p-4 text-sm text-ink-muted">
                    No downstream berths — click Add downstream berth when this event should send winners to another tournament.
                  </div>
                )}
              </div>
            </Panel>
          </div>

          <JsonPreview
            title="Tournament Payload Preview"
            subtitle="This is the JSON body sent to `POST /api/tournaments` when you click Create Tournament."
            payload={payloadPreview}
          />

          <div id="tournament-import">
            <Panel
              title="CSV Import"
              subtitle="Fast path when you already have tournament data in the backend's four-section CSV layout."
              followExpandAll={false}
              defaultExpanded={false}
              action={
                <ActionButton type="button" tone="accent" onClick={handleImportTournament} disabled={importTournamentAction.loading || createTournamentAction.loading}>
                  {importTournamentAction.loading ? 'Importing...' : 'Import CSV'}
                </ActionButton>
              }
            >
              <HelpPanel title="CSV section layout" summary="Blank lines separate four blocks: tournament header, stages, stage advancement rules, downstream berths.">
                <HelpList
                  items={[
                    'Section 1 — one row: tournament_name, type, season, is_recurring, recurrence_years',
                    'Section 2 — one row per stage: stage_number, stage_name, format, config_json (escaped JSON string)',
                    'Section 3 — optional stage advancement: stage, from_group, qualifier_type, spots, to_stage, to_group',
                    'Section 4 — optional downstream berths: target_tournament_id, target_season, qualifier_type, spots, notes',
                  ]}
                />
                <HelpCallout title="When to use CSV instead of the form">
                  Bulk authoring, copying from spreadsheets, or repeating a template. Config JSON must be valid inside the CSV cell — double-quote and escape inner quotes.
                </HelpCallout>
                <HelpCallout tone="warning" title="CSV vs form">
                  Import bypasses the form entirely. Fix errors in the pasted text and re-import; there is no merge with fields above.
                </HelpCallout>
              </HelpPanel>

              <div className="mt-4">
              <Field label="CSV Text" hint="Blank lines split the tournament, stage, advancement, and qualifier sections.">
                <TextAreaInput
                  rows={14}
                  value={csvText}
                  onChange={(event) => setCsvText(event.target.value)}
                  placeholder={`tournament_name,type,season,is_recurring,recurrence_years
World Club Championship,international,2026,false,

stage_number,stage_name,format,config_json
1,Group Stage,pool_play,"{\\"groups\\":[{\\"name\\":\\"Group A\\"},{\\"name\\":\\"Group B\\"}],\\"games_per_pair\\":1}"
2,Championship,single_elim,"{\\"team_count\\":8,\\"seeded\\":true,\\"rounds\\":[{\\"round\\":1,\\"games\\":3},{\\"round\\":2,\\"games\\":5},{\\"round\\":3,\\"games\\":7}]}"

stage,from_group,qualifier_type,spots,to_stage,to_group
1,Group A,top_n,1,2,

target_tournament_id,target_season,qualifier_type,spots,notes
,2026,tournament_winner,1,WBC champion berth`}
                />
              </Field>
              </div>
            </Panel>
          </div>

          <div className="flex flex-wrap items-center justify-end gap-3 border-t border-rule pt-4">
            <ActionButton
              type="submit"
              tone="accent"
              disabled={createTournamentAction.loading || importTournamentAction.loading}
            >
              {createTournamentAction.loading ? 'Creating...' : 'Create tournament'}
            </ActionButton>
          </div>
        </form>

        <AuthoringGuideRail
          title="Guide"
          subtitle="Section jumps and readiness while you shape the tournament."
          sections={visibleSections}
          checks={readinessChecks}
        >
          <HelpText>
            Payload JSON lives at the bottom near berths. Use this rail to jump sections without scrolling past the form.
          </HelpText>
        </AuthoringGuideRail>
      </AuthoringPageGrid>
    </div>
      </AuthoringDensity>
    </AuthoringErrorBoundary>
  )
}

export default CreateTournament
