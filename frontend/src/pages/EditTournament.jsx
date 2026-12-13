/*
 * FILE GUIDE — EditTournament.jsx
 * What this is: Edit existing tournament configuration.
 * What the user sees: Pre-filled authoring form for stages and qualifiers.
 * API endpoints: PATCH /api/tournaments/:id
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { ClubEntrantsPanel } from '../components/ClubEntrantsPanel.jsx'
import { NationalEntrantsPanel } from '../components/NationalEntrantsPanel.jsx'
import {
  ActionButton,
  AuthoringDensity,
  Field,
  useConfirmDialog,
  FieldGrid,
  HelpList,
  HelpPanel,
  HelpText,
  SelectInput,
  StatPill,
  StatPillGrid,
  StatusBanner,
  TextInput,
  ToggleField,
} from '../components/AuthoringKit.jsx'
import { authoringChromeClass } from '../lib/authoringChrome.js'
import AuthoringCreateCloneActions from '../components/AuthoringCreateCloneActions.jsx'
import BerthRecipesEditor from '../components/BerthRecipesEditor.jsx'
import StageConfigFields from '../components/StageConfigFields.jsx'
import StageListCard from '../components/StageListCard.jsx'
import { TournamentRulePackSection } from '../components/RulePackFields.jsx'
import TournamentHostFields from '../components/TournamentHostFields.jsx'
import {
  calendarPositionOptions,
  calendarRowForTournament,
  currentCalendarPositionValue,
  resolveCalendarPositionValue,
} from '../lib/calendarPosition.js'
import { defaultHostRecurrence } from '../lib/tournamentHostSites.js'
import { YOUTH_AGE_BANDS } from '../lib/youthTournamentTemplates.js'
import { EDIT_TOURNAMENT_TIPS } from '../lib/tournamentFieldTips.js'
import StageGraphBuilder, { StageReorderButtons } from '../components/StageGraphBuilder.jsx'
import { reorderStages, stageGraphErrorMessage, stageReorderLockReason } from '../lib/stageGraph.js'
import { deleteJson, patchJson, postJson, useApiAction, useJson } from '../lib/api.js'
import { rulePackFormFields, rulePackToApi } from '../lib/rulePack.js'
import {
  defaultConfigFields,
  resolveStageConfig,
  validateStageConfigFields,
} from '../lib/stageConfigForm.js'
import {
  TARGET_TOURNAMENT_SELF,
  BERTH_EDITION_THIS,
  BERTH_EDITION_NEXT,
  ALL_GROUPS_VALUE,
  advancementQualifierTypes,
  allowsMultiLeagueClubEntrants,
  berthTargetLabel,
  buildClubEntryConfig,
  buildNationalEntryConfig,
  cleanText,
  clubEntryModeFromConfig,
  initialCustomConfigText,
  clubStandingsLeagueIds,
  defaultRecurrenceForType,
  destinationStageGroupNameOptions,
  isAmericasLeagueRegion,
  downstreamQualifierTypes,
  entryRulesFromConfig,
  hasStartedAdvancementRule,
  hasStartedEntryRule,
  hasStartedQualifierSpot,
  isClubSourced,
  isGacType,
  isLeagueSourcedType,
  isNationalSourced,
  isSingleLeagueSourcedType,
  isTeamSourceLocked,
  nationIdsFromConfig,
  lockedTeamSourceForType,
  optionalInteger,
  parseJsonConfig,
  berthRecipeError,
  createBerthRecipe,
  qualifiersFromApi,
  recipesFromApi,
  recipesToPayload,
  qualifiersToPayload,
  seedingFromConfig,
  stageFormatOptions,
  stageGroupNameOptions,
  stageStatusOptions,
  estimateStageEntrantCounts,
  formatEntrantCount,
  teamIdsFromConfig,
  totalEntrantCount,
  stagesFromApi,
  stagesToPayload,
  stringifyConfig,
  teamSourceOptions,
  tournamentHubScope,
  tournamentSeriesOptions,
  tournamentTypeOptions,
} from '../lib/tournamentAuthoring.js'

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
 * Info From Tournament.
 */
function infoFromTournament(data) {
  const leagueIds = data.league_ids?.length ? data.league_ids : data.entry_config?.league_ids || []
  const info = {
    name: data.name || '',
    type: data.type || 'international',
    team_source: data.team_source || 'club',
    age_band: data.age_band || '',
    season: data.season != null ? String(data.season) : '',
    insert_after_schedule_id: '',
    league_id: data.league_id != null ? String(data.league_id) : '',
    logo_path: data.stored_logo_path || '',
    // Engine uses in_progress; edit form historically labeled it "active".
    status: data.status === 'in_progress' ? 'active' : (data.status || 'upcoming'),
    is_recurring: Boolean(data.is_recurring),
    recurrence_years: data.recurrence_years != null ? String(data.recurrence_years) : '',
    prestige: data.prestige != null ? String(data.prestige) : '5',
    rule_pack_override: Boolean(data.rule_pack),
    rule_pack: data.rule_pack ? rulePackFormFields(data.rule_pack) : null,
    host_sites: Array.isArray(data.host_sites) && data.host_sites.length > 0
      ? data.host_sites
      : (data.host_nation_id != null || data.host_ballpark_id != null
        ? [{
            nation_id: data.host_nation_id ?? null,
            ballpark_id: data.host_ballpark_id ?? null,
          }]
        : []),
    host_pool: data.host_pool || data.host_cities || [],
    host_uses_home_ballparks: Boolean(data.host_uses_home_ballparks),
    host_conflict_warning: data.host_conflict_warning || null,
    host_recurrence: data.host_recurrence || defaultHostRecurrence(data.abbreviation),
    abbreviation: data.abbreviation || '',
    attachedLeagueIds: leagueIds.map(String),
    entryConfig: data.entry_config || null,
    entryConfigText: stringifyConfig(data.entry_config),
  }
  const lockedSource = lockedTeamSourceForType(info.type)
  if (lockedSource) {
    info.team_source = lockedSource
  }
  return info
}

/**
 * Build Update Payload.
 */
function buildUpdatePayload(
  info,
  stages,
  qualifierSpots,
  berthRecipes = [],
  entryRules,
  seeding,
  selectedNationIds = [],
  clubEntryMode = 'standings',
  selectedTeamIds = [],
  customConfigText = '{}',
) {
  const season = optionalInteger(info.season)
  const payload = {
    name: cleanText(info.name),
    abbreviation: cleanText(info.abbreviation) || null,
    type: cleanText(info.type),
    team_source: cleanText(info.team_source) || 'club',
    season,
    ...(info.insert_after_schedule_id ? { insert_after_schedule_id: info.insert_after_schedule_id } : {}),
    logo_path: cleanText(info.logo_path) ?? null,
    status: cleanText(info.status) === 'active' ? 'in_progress' : cleanText(info.status),
    apply_live_team_edits: true,
    is_recurring: info.is_recurring,
    recurrence_years: info.is_recurring ? optionalInteger(info.recurrence_years) : null,
    prestige: optionalInteger(info.prestige) ?? 5,
    age_band: cleanText(info.age_band) || null,
    rule_pack: info.rule_pack_override ? rulePackToApi(info.rule_pack) : null,
    host_sites: Array.isArray(info.host_sites) ? info.host_sites : [],
    host_recurrence: info.is_recurring
      ? (info.host_recurrence || defaultHostRecurrence(info.abbreviation))
      : 'clear',
    stages: stagesToPayload(stages),
    qualifier_spots: qualifiersToPayload(qualifierSpots, season),
    berth_recipes: recipesToPayload(berthRecipes),
  }

  if (isNationalSourced(info)) {
    // Always send entry_config so clears round-trip (unlike create POST omit).
    payload.entry_config = buildNationalEntryConfig({ selectedNationIds, stages })
  } else if (isGacType(info.type)) {
    payload.entry_config = null
    payload.league_id = null
  } else if (isClubSourced(info)) {
    const leagueIds = clubStandingsLeagueIds({
      type: info.type,
      attachedLeagueIds: info.attachedLeagueIds,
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
    // null clears stale standings/manual/custom config when mode yields nothing.
    payload.entry_config = entryConfig ?? null
    if (isSingleLeagueSourcedType(info.type)) {
      payload.league_id = optionalInteger(info.league_id) ?? null
    } else if (allowsMultiLeagueClubEntrants(info.type)) {
      payload.league_id = null
    }
  }

  return payload
}

/**
 * Create Entry Rule.
 */
function createEntryRule() {
  return {
    id: `entry-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    league_id: '',
    scope: 'division',
    scope_id: '',
    selection: 'top_n',
    spots: '1',
    after: '0',
  }
}

/**
 * Create a blank stage matching Create Tournament defaults.
 */
function createStage(index = 0) {
  const stageNumber = index + 1
  const format = stageNumber === 1 ? 'pool_play' : 'single_elim'
  return {
    id: `stage-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    stage_number: stageNumber,
    name: stageNumber === 1 ? 'Group Stage' : `Stage ${stageNumber}`,
    format,
    status: 'pending',
    current_bracket_round: '',
    config_fields: defaultConfigFields(format),
    config_extra: {},
    groups: stageNumber === 1 ? [{ id: `group-${Date.now()}`, name: 'Group A' }] : [],
    advancement_rules: [],
  }
}

/**
 * Create Advancement Rule.
 */
function createAdvancementRule() {
  return {
    id: `adv-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    from_group: '',
    qualifier_type: 'top_n',
    spots: '1',
    to_stage: '',
    to_group: '',
  }
}

/**
 * Create Qualifier Spot.
 */
function createQualifierSpot() {
  return {
    id: `qual-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    target_series_key: TARGET_TOURNAMENT_SELF,
    edition: BERTH_EDITION_THIS,
    target_tournament_id: TARGET_TOURNAMENT_SELF,
    qualifier_type: '',
    spots: '1',
    notes: '',
  }
}

/**
 * React component: Edit Tournament Form.
 */
function EditTournamentForm({ tournamentId, tournamentData, leagues, tournaments, qualifiersData, nations, teams, onReload }) {
  const navigate = useNavigate()
  const worldRules = useJson('/api/world/rule-pack')
  const [info, setInfo] = useState(() => infoFromTournament(tournamentData))
  const calendar = useJson(info.season ? `/api/calendar/${info.season}` : null, {
    enabled: Boolean(optionalInteger(info.season)),
    deps: [info.season],
  })
  const calendarRows = calendar.data || []
  const [stages, setStages] = useState(() => stagesFromApi(tournamentData.stages))
  const [stageEditorMode, setStageEditorMode] = useState('list')
  const [qualifierSpots, setQualifierSpots] = useState(() =>
    qualifiersFromApi(qualifiersData, {
      sourceSeason: tournamentData.season,
      tournaments: tournaments.data || [],
      selfTournamentId: tournamentData.id,
      selfName: tournamentData.name,
      selfAbbreviation: tournamentData.abbreviation,
    }),
  )
  const [berthRecipes, setBerthRecipes] = useState(() => recipesFromApi(tournamentData.berth_recipes || []))
  const [entryRules, setEntryRules] = useState(() => entryRulesFromConfig(tournamentData.entry_config))
  const [seeding, setSeeding] = useState(() => seedingFromConfig(tournamentData.entry_config))
  const [selectedNationIds, setSelectedNationIds] = useState(() => nationIdsFromConfig(tournamentData.entry_config))
  const [clubEntryMode, setClubEntryMode] = useState(() => clubEntryModeFromConfig(tournamentData.entry_config, tournamentData.type))
  const [selectedTeamIds, setSelectedTeamIds] = useState(() => teamIdsFromConfig(tournamentData.entry_config))
  const [customConfigText, setCustomConfigText] = useState(() =>
    initialCustomConfigText(tournamentData.entry_config, clubEntryModeFromConfig(tournamentData.entry_config, tournamentData.type)),
  )
  const [notice, setNotice] = useState(null)
  const saveAction = useApiAction((payload) => patchJson(`/api/tournaments/${tournamentId}`, payload))
  const restartAction = useApiAction((id) => postJson(`/api/tournaments/${id}/restart`, {}))
  const deleteAction = useApiAction((id) => deleteJson(`/api/tournaments/${id}`))
  const { requestConfirm, confirmDialog } = useConfirmDialog()

  const usesNationalEntrants = isNationalSourced(info)
  const usesClubEntrants = isClubSourced(info) && !isGacType(info.type)
  const isMultiLeague =
    allowsMultiLeagueClubEntrants(info.type) &&
    (isLeagueSourcedType(info.type) || clubEntryMode === 'standings')
  const leagueId = optionalInteger(info.league_id)
  const inheritedPack = useMemo(() => {
    const league = (leagues.data || []).find((row) => String(row.id) === String(info.league_id))
    return league || worldRules.data?.pack || null
  }, [leagues.data, info.league_id, worldRules.data])
  const leagueStructure = useJson(leagueId ? `/api/leagues/${leagueId}/divisions` : null, { enabled: Boolean(leagueId) })
  const attachedLeagues = useMemo(
    () => (leagues.data || []).filter((league) => info.attachedLeagueIds.includes(String(league.id))),
    [info.attachedLeagueIds, leagues.data],
  )
  const americasLeagueIds = useMemo(
    () => (leagues.data || []).filter((league) => isAmericasLeagueRegion(league.region)).map((league) => String(league.id)),
    [leagues.data],
  )

  const validationError = useMemo(() => {
    if (!cleanText(info.name)) return 'Tournament name is required.'
    if (!cleanText(info.type)) return 'Tournament type is required.'
    if (!optionalInteger(info.season)) return 'Season is required.'
    if (!cleanText(info.team_source)) return 'Choose whether entrants are club teams or national teams.'
    if (cleanText(info.age_band)?.toLowerCase() === 'u15') return 'There is no U15 tournament. Choose U18 or U21.'
    if (cleanText(info.age_band) && cleanText(info.team_source) !== 'national') {
      return 'U18 and U21 tournaments use national teams.'
    }
    const lockedSource = lockedTeamSourceForType(info.type)
    if (lockedSource && cleanText(info.team_source) !== lockedSource) {
      return `Team source must be ${lockedSource} for ${cleanText(info.type)} tournaments.`
    }
    if (info.is_recurring && !optionalInteger(info.recurrence_years)) {
      return 'Recurrence years is required when recurring is enabled.'
    }
    if (isSingleLeagueSourcedType(info.type) && !optionalInteger(info.league_id)) {
      return 'League is required for Postseason I tournaments.'
    }
    if (isMultiLeague && isLeagueSourcedType(info.type) && !info.attachedLeagueIds.length) {
      return 'Select at least one league for multi-league postseason tournaments.'
    }
    if (isGacType(info.type)) {
      // Berth-assembled; no standings entry_config required.
    } else if (usesNationalEntrants && !selectedNationIds.length) {
      return 'National-sourced tournaments need at least one nation selected.'
    }
    if (usesClubEntrants && !isLeagueSourcedType(info.type)) {
      if (clubEntryMode === 'manual' && !selectedTeamIds.length) {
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
        if (isMultiLeague && !info.attachedLeagueIds.length) {
          return 'Attach at least one league for multi-league entrant rules.'
        }
        const attachedIdSet = new Set(info.attachedLeagueIds.map(String))
        const enteredRules = entryRules.filter(hasStartedEntryRule)
        const invalidEntryRule = enteredRules.find((rule) => {
          if (
            !cleanText(rule.scope) ||
            !cleanText(rule.selection) ||
            !optionalInteger(rule.spots) ||
            (cleanText(rule.scope) !== 'league' && !optionalInteger(rule.scope_id))
          ) {
            return true
          }
          if (isMultiLeague && !attachedIdSet.has(String(rule.league_id))) {
            return true
          }
          return false
        })
        if (invalidEntryRule) {
          if (isMultiLeague) {
            return 'Each league entrant rule needs an attached league, scope, selection, spots, and a division/subleague when scope is not the whole league.'
          }
          return 'Each league entrant rule needs scope, selection, spots, and a division/subleague when scope is not the whole league.'
        }
        if (!cleanText(seeding.order)) {
          return 'Choose a seeding order for league entrants.'
        }
      }
    }
    if (usesClubEntrants && isLeagueSourcedType(info.type)) {
      const enteredRules = entryRules.filter(hasStartedEntryRule)
      if (!enteredRules.length) {
        return 'Postseason tournaments need at least one league entrant rule.'
      }
      const attachedIdSet = new Set(info.attachedLeagueIds.map(String))
      const invalidEntryRule = enteredRules.find((rule) => {
        if (!cleanText(rule.scope) || !cleanText(rule.selection) || !optionalInteger(rule.spots)) {
          return true
        }
        if (cleanText(rule.scope) !== 'league' && !optionalInteger(rule.scope_id)) {
          return true
        }
        if (isMultiLeague && !attachedIdSet.has(String(rule.league_id))) {
          return true
        }
        return false
      })
      if (invalidEntryRule) {
        if (isMultiLeague) {
          return 'Each league entrant rule needs an attached league, scope, selection, spots, and a division/subleague when scope is not the whole league.'
        }
        return 'Each league entrant rule needs scope, selection, spots, and a division/subleague when scope is not the whole league.'
      }
      if (!cleanText(seeding.order)) {
        return 'Choose a seeding order for league entrants.'
      }
    }
    if (!stages.length) {
      return 'Add at least one stage before saving.'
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
  }, [
    info,
    stages,
    qualifierSpots,
    berthRecipes,
    usesNationalEntrants,
    usesClubEntrants,
    selectedNationIds,
    clubEntryMode,
    selectedTeamIds,
    customConfigText,
    entryRules,
    seeding,
  ])

  const previewEntryConfig = useMemo(() => {
    if (usesNationalEntrants) {
      return buildNationalEntryConfig({ selectedNationIds, stages })
    }
    if (usesClubEntrants) {
      const leagueIds = clubStandingsLeagueIds({
        type: info.type,
        attachedLeagueIds: info.attachedLeagueIds,
        leagueId: info.league_id,
      })
      return (
        buildClubEntryConfig({
          mode: isLeagueSourcedType(info.type) ? 'standings' : clubEntryMode,
          entryRules,
          seeding,
          leagueIds,
          selectedTeamIds,
          customConfigText,
        }) || {}
      )
    }
    return {}
  }, [
    usesNationalEntrants,
    usesClubEntrants,
    selectedNationIds,
    stages,
    info.type,
    info.league_id,
    info.attachedLeagueIds,
    clubEntryMode,
    entryRules,
    seeding,
    selectedTeamIds,
    customConfigText,
  ])

  const stageEntrantCounts = useMemo(
    () =>
      estimateStageEntrantCounts(stages, {
        teamSource: info.team_source,
        entryConfig: previewEntryConfig,
        entryRules,
        selectedNationIds,
        selectedTeamIds,
      }),
    [stages, info.team_source, previewEntryConfig, entryRules, selectedNationIds, selectedTeamIds],
  )
  const openingEntrantCount = useMemo(() => totalEntrantCount(stageEntrantCounts), [stageEntrantCounts])
  const targetSeriesOptions = useMemo(
    () =>
      tournamentSeriesOptions(tournaments.data || [], {
        selfName: cleanText(info.name) || tournamentData.name,
        selfAbbreviation: cleanText(info.abbreviation) || tournamentData.abbreviation,
      }),
    [tournaments.data, info.name, info.abbreviation, tournamentData.name, tournamentData.abbreviation],
  )

  function updateInfo(key, value) {
    setInfo((current) => {
      const next = { ...current, [key]: value }
      if (key === 'type') {
        const lockedSource = lockedTeamSourceForType(value)
        if (lockedSource) next.team_source = lockedSource
        if (isGacType(value)) {
          next.league_id = ''
          next.attachedLeagueIds = []
        } else if (allowsMultiLeagueClubEntrants(value)) {
          next.league_id = ''
        }
        const recurrence = defaultRecurrenceForType(value)
        if (recurrence) {
          next.is_recurring = recurrence.is_recurring
          next.recurrence_years = recurrence.recurrence_years
        }
        if (!allowsMultiLeagueClubEntrants(value)) {
          next.attachedLeagueIds = []
        }
      }
      return next
    })
  }

  function toggleAttachedLeague(leagueId, checked) {
    const id = String(leagueId)
    setInfo((current) => ({
      ...current,
      attachedLeagueIds: checked
        ? [...new Set([...current.attachedLeagueIds, id])]
        : current.attachedLeagueIds.filter((value) => value !== id),
    }))
    setEntryRules((current) =>
      current.map((rule) => (String(rule.league_id) === id && !checked ? { ...rule, league_id: '', scope_id: '' } : rule)),
    )
  }

  function attachAmericasLeagues() {
    if (!americasLeagueIds.length) {
      return
    }
    setInfo((current) => ({
      ...current,
      attachedLeagueIds: [...new Set([...current.attachedLeagueIds, ...americasLeagueIds])],
    }))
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

  function updateStage(index, key, value) {
    setStages((current) =>
      current.map((stage, stageIndex) => {
        if (stageIndex !== index) {
          return stage
        }
        if (key === 'format') {
          return {
            ...stage,
            format: value,
            config_fields: defaultConfigFields(value),
            config_extra: {},
          }
        }
        return { ...stage, [key]: value }
      }),
    )
  }

  function updateStageConfigField(stageIndex, field, value) {
    setStages((current) =>
      current.map((stage, index) =>
        index === stageIndex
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

  function addStageRoundBestOf(stageIndex) {
    setStages((current) =>
      current.map((stage, index) => {
        if (index !== stageIndex) {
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

  function updateStageRoundBestOf(stageIndex, rowIndex, field, value) {
    setStages((current) =>
      current.map((stage, index) => {
        if (index !== stageIndex) {
          return stage
        }
        const fields = stage.config_fields || defaultConfigFields(stage.format)
        const roundBestOf = [...(fields.round_best_of || [])]
        roundBestOf[rowIndex] = { ...roundBestOf[rowIndex], [field]: value }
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

  function removeStageRoundBestOf(stageIndex, rowIndex) {
    setStages((current) =>
      current.map((stage, index) => {
        if (index !== stageIndex) {
          return stage
        }
        const fields = stage.config_fields || defaultConfigFields(stage.format)
        return {
          ...stage,
          config_fields: {
            ...fields,
            round_best_of: (fields.round_best_of || []).filter((_, i) => i !== rowIndex),
          },
        }
      }),
    )
  }

  function updateStageGroup(stageIndex, groupIndex, value) {
    setStages((current) =>
      current.map((stage, index) =>
        index === stageIndex
          ? {
              ...stage,
              groups: stage.groups.map((group, gIndex) => (gIndex === groupIndex ? { ...group, name: value } : group)),
            }
          : stage,
      ),
    )
  }

  function addStageGroup(stageIndex) {
    setStages((current) =>
      current.map((stage, index) =>
        index === stageIndex
          ? {
              ...stage,
              groups: [
                ...stage.groups,
                {
                  id: `group-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
                  name: `Group ${String.fromCharCode(65 + stage.groups.length)}`,
                },
              ],
            }
          : stage,
      ),
    )
  }

  function removeStageGroup(stageIndex, groupIndex) {
    setStages((current) =>
      current.map((stage, index) =>
        index === stageIndex
          ? { ...stage, groups: stage.groups.filter((_, gIndex) => gIndex !== groupIndex) }
          : stage,
      ),
    )
  }

  function addStage() {
    setStages((current) => [...current, createStage(current.length)])
  }

  const reorderReason = stageReorderLockReason(tournamentData.stages)

  function applyStageReorderResult(next) {
    setStages(next.stages)
    setQualifierSpots(next.qualifierSpots)
    setBerthRecipes(next.berthRecipes)
    updateInfo('host_sites', next.hostSites)
  }

  function applyStageReorder(fromIndex, toIndex) {
    if (reorderReason) return
    applyStageReorderResult(
      reorderStages(stages, fromIndex, toIndex, {
        qualifierSpots,
        berthRecipes,
        hostSites: info.host_sites,
      }),
    )
  }

  function removeStage(stageIndex) {
    setStages((current) => {
      if (current.length <= 1) {
        return current
      }
      return current
        .filter((_, index) => index !== stageIndex)
        .map((stage, index) => ({ ...stage, stage_number: index + 1 }))
    })
  }

  function addAdvancementRule(stageIndex) {
    setStages((current) =>
      current.map((stage, index) =>
        index === stageIndex
          ? { ...stage, advancement_rules: [...stage.advancement_rules, createAdvancementRule()] }
          : stage,
      ),
    )
  }

  function updateAdvancementRule(stageIndex, ruleIndex, key, value) {
    setStages((current) =>
      current.map((stage, index) =>
        index === stageIndex
          ? {
              ...stage,
              advancement_rules: stage.advancement_rules.map((rule, rIndex) =>
                rIndex === ruleIndex ? { ...rule, [key]: value } : rule,
              ),
            }
          : stage,
      ),
    )
  }

  function removeAdvancementRule(stageIndex, ruleIndex) {
    setStages((current) =>
      current.map((stage, index) =>
        index === stageIndex
          ? {
              ...stage,
              advancement_rules: stage.advancement_rules.filter((_, rIndex) => rIndex !== ruleIndex),
            }
          : stage,
      ),
    )
  }

  function updateQualifierSpot(index, key, value) {
    setQualifierSpots((current) =>
      current.map((spot, spotIndex) => (spotIndex === index ? { ...spot, [key]: value } : spot)),
    )
  }

  function addQualifierSpot() {
    setQualifierSpots((current) => [...current, createQualifierSpot()])
  }

  function removeQualifierSpot(index) {
    setQualifierSpots((current) => current.filter((_, spotIndex) => spotIndex !== index))
  }

  function tournamentIsLive() {
    const liveStatuses = new Set(['in_progress', 'active', 'complete'])
    if (liveStatuses.has(String(tournamentData.status || '').toLowerCase())) return true
    if (liveStatuses.has(String(info.status || '').toLowerCase())) return true
    return (stages || []).some((stage) => {
      const status = String(stage.status || '').toLowerCase()
      return status === 'in_progress' || status === 'complete' || status === 'active'
    })
  }

  async function handleSave(event) {
    event.preventDefault()
    if (validationError) return

    if (tournamentIsLive()) {
      const confirmed = await requestConfirm({
        title: 'Save live tournament?',
        message:
          'This tournament is already underway (or complete).\n\n'
          + 'Editing teams or stage entrants mid-tournament will update live entries for '
          + 'affected stages and clear their schedules/results so the new field can play.\n\n'
          + 'Continue anyway?',
      })
      if (!confirmed) return
    }

    setNotice(null)
    try {
      const updated = await saveAction.execute(
        buildUpdatePayload(
          info,
          stages,
          qualifierSpots,
          berthRecipes,
          entryRules,
          seeding,
          selectedNationIds,
          clubEntryMode,
          selectedTeamIds,
          customConfigText,
        ),
      )
      setInfo(infoFromTournament(updated))
      setStages(stagesFromApi(updated.stages))
      setEntryRules(entryRulesFromConfig(updated.entry_config))
      setSeeding(seedingFromConfig(updated.entry_config))
      setSelectedNationIds(nationIdsFromConfig(updated.entry_config))
      setClubEntryMode(clubEntryModeFromConfig(updated.entry_config, updated.type))
      setSelectedTeamIds(teamIdsFromConfig(updated.entry_config))
      setCustomConfigText(initialCustomConfigText(updated.entry_config, clubEntryModeFromConfig(updated.entry_config, updated.type)))
      setNotice({
        tone: 'success',
        title: 'Tournament saved',
        message: `${updated.name} was updated successfully.`,
      })
      onReload()
    } catch {
      setNotice(null)
    }
  }

  async function handleRestart() {
    const confirmed = await requestConfirm({
      title: 'Restart tournament?',
      message:
        `Restart "${tournamentData.name}"?\n\nThis rewinds the world to the start of this tournament edition, clearing its later results and restoring the year, day, and game count to that point. Stage structure, configs, and stage-1 seeds are kept so you can sim the edition again from the beginning.`,
    })
    if (!confirmed) {
      return
    }

    try {
      await restartAction.execute(tournamentData.id)
      setNotice({
        tone: 'success',
        title: 'Tournament restarted',
        message: `${tournamentData.name} was reset for a fresh sim.`,
      })
      onReload()
    } catch {
      // restartAction.error banner below
    }
  }

  async function handleDelete() {
    const confirmed = await requestConfirm({
      title: 'Delete tournament?',
      message:
        `Delete "${tournamentData.name}"?\n\nThis removes the tournament, its stages, bracket games, and linked game records. This cannot be undone.`,
      confirmLabel: 'Delete',
      tone: 'danger',
    })
    if (!confirmed) {
      return
    }

    try {
      await deleteAction.execute(tournamentData.id)
      navigate(`/tournaments?scope=${tournamentHubScope(tournamentData)}`)
    } catch {
      // deleteAction.error banner below
    }
  }

  return (
    <AuthoringDensity>
    <div className="space-y-4">
      <PageHeader
        eyebrow="Edit Tournament"
        title={tournamentData.name}
        subtitle="Update name, entrants, stages, advancement rules, and downstream berths."
        actions={
          <div className="edit-tournament-chrome flex flex-wrap items-center gap-2">
            <HelpPanel
              title="Edit tournament"
              summary="Update name, entrants, stages, advancement rules, and downstream berths. Header actions: Create, Clone, Restart, Delete, Save, View."
              triggerClassName={authoringChromeClass('default', 'shrink-0')}
            >
              <HelpText>
                Validation errors stay above the form. Berth recipes and on-field rules stay closed until you open them.
              </HelpText>
              <HelpList
                items={[
                  'General settings cover identity, prestige, calendar placement, and recurrence.',
                  'Stages and advancement rules move teams inside this tournament.',
                  'Berth recipes promise slots in another event. Open that section only when you need the link.',
                  'Create starts a blank tournament; Clone prefills from this one.',
                  'Restart clears results for a fresh sim; Delete removes the tournament.',
                  'Save writes your edits; View returns to the read-only tournament page.',
                ]}
              />
            </HelpPanel>
            <AuthoringCreateCloneActions
              createTo="/create-tournament"
              cloneTo={`/create-tournament?cloneFrom=${tournamentId}`}
            />
            <ActionButton
              type="button"
              tone="restart"
              onClick={handleRestart}
              disabled={restartAction.loading || deleteAction.loading}
            >
              {restartAction.loading ? 'Restarting…' : 'Restart tournament'}
            </ActionButton>
            <ActionButton
              type="button"
              tone="delete"
              onClick={handleDelete}
              disabled={deleteAction.loading || restartAction.loading}
            >
              {deleteAction.loading ? 'Deleting…' : 'Delete tournament'}
            </ActionButton>
            <ActionButton type="submit" form="edit-tournament-form" tone="save" disabled={saveAction.loading || Boolean(validationError)}>
              {saveAction.loading ? 'Saving...' : 'Save changes'}
            </ActionButton>
            <Link to={`/tournaments/${tournamentId}`} className={authoringChromeClass('view')}>
              View tournament
            </Link>
          </div>
        }
      />

      {notice ? <StatusBanner tone={notice.tone} title={notice.title} message={notice.message} /> : null}
      {saveAction.error ? (
        <StatusBanner tone="error" title="Save failed" message={saveAction.error.message || 'The server rejected the tournament update.'} />
      ) : null}
      {restartAction.error ? (
        <StatusBanner tone="error" title="Restart failed" message={restartAction.error.message || 'Could not restart this tournament.'} />
      ) : null}
      {deleteAction.error ? (
        <StatusBanner tone="error" title="Delete failed" message={deleteAction.error.message || 'Could not delete this tournament.'} />
      ) : null}
      {validationError ? <StatusBanner tone="warning" title="Fix required fields" message={validationError} /> : null}

      <Panel title="Entrant counts" subtitle="Opening field size and per-stage team totals from your current form values.">
        <StatPillGrid>
          <StatPill
            label="Saved opening teams"
            value={formatEntrantCount(tournamentData.total_entrants, tournamentData.entrant_count_source)}
            tone={tournamentData.total_entrants ? 'success' : 'default'}
          />
          <StatPill
            label="Preview opening teams"
            value={formatEntrantCount(openingEntrantCount.count, openingEntrantCount.source)}
            tone={openingEntrantCount.count ? 'accent' : 'default'}
          />
        </StatPillGrid>
        {stages.length ? (
          <div className="mt-4 grid gap-2 sm:grid-cols-2">
            {stages.map((stage, index) => {
              const savedStage = tournamentData.stages?.find(
                (candidate) => candidate.stage_number === (optionalInteger(stage.stage_number) ?? index + 1),
              )
              const previewCount = stageEntrantCounts[index]
              return (
                <div
                  key={stage.id || `stage-${index}`}
                  className="rounded-xl border border-slate-800/80 bg-slate-950/50 px-2 py-1.5 text-sm text-slate-300"
                >
                  <span className="font-semibold text-white">
                    Stage {optionalInteger(stage.stage_number) ?? index + 1}: {stage.name || 'Untitled'}
                  </span>
                  <span className="mt-1 block text-xs text-slate-400">
                    Saved: {formatEntrantCount(savedStage?.entry_count, savedStage?.entry_count_source)} · Preview:{' '}
                    {formatEntrantCount(previewCount?.count, previewCount?.source)}
                  </span>
                </div>
              )
            })}
          </div>
        ) : null}
      </Panel>

      <form id="edit-tournament-form" onSubmit={handleSave} className="space-y-6">
        <Panel title="General settings" subtitle="Identity, prestige (1–10), calendar placement, and recurrence.">
          <FieldGrid>
            <Field label="Tournament Name" hint="Required">
              <TextInput value={info.name} onChange={(event) => updateInfo('name', event.target.value)} />
            </Field>
            <Field
              label="Abbreviation"
              hint="Short code for directories and logos (e.g. WC, OLY)"
              tip={EDIT_TOURNAMENT_TIPS.abbreviation}
            >
              <TextInput
                value={info.abbreviation || ''}
                onChange={(event) => updateInfo('abbreviation', event.target.value)}
                placeholder="WC"
              />
            </Field>
            <Field
              label="Prestige"
              hint="1–10 — how important this event is (Elo + Legacy pots)"
              tip={EDIT_TOURNAMENT_TIPS.prestige}
            >
              <SelectInput value={info.prestige ?? '5'} onChange={(event) => updateInfo('prestige', event.target.value)}>
                {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((value) => (
                  <option key={value} value={String(value)}>
                    {value}
                  </option>
                ))}
              </SelectInput>
            </Field>
            <Field label="Tournament Type" tip={EDIT_TOURNAMENT_TIPS.type}>
              <SelectInput value={info.type} onChange={(event) => updateInfo('type', event.target.value)}>
                {tournamentTypeOptions.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </SelectInput>
            </Field>
            <Field
              label="Team Source"
              hint={isTeamSourceLocked(info.type) ? teamSourceLockHint(info.type) : undefined}
              tip={
                isTeamSourceLocked(info.type)
                  ? teamSourceLockHint(info.type)
                  : EDIT_TOURNAMENT_TIPS.teamSourceUnlocked
              }
            >
              <SelectInput value={info.team_source} disabled={isTeamSourceLocked(info.type)} onChange={(event) => updateInfo('team_source', event.target.value)}>
                {teamSourceOptions.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </SelectInput>
            </Field>
            <Field
              label="Age band"
              hint="U18 and U21 only. There is no U15."
              tip={EDIT_TOURNAMENT_TIPS.ageBand}
            >
              <SelectInput value={info.age_band || ''} onChange={(event) => updateInfo('age_band', event.target.value)}>
                {YOUTH_AGE_BANDS.map((option) => (
                  <option key={option.value || 'open'} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </SelectInput>
            </Field>
            <Field label="Season" tip={EDIT_TOURNAMENT_TIPS.season}>
              <TextInput type="number" min="1900" value={info.season} onChange={(event) => updateInfo('season', event.target.value)} />
            </Field>
            <Field
              label="Calendar position"
              hint="Every slot on the year list. Leave this on the current spot unless you want to move the event."
              tip={EDIT_TOURNAMENT_TIPS.calendarPosition}
            >
              <SelectInput
                value={resolveCalendarPositionValue(
                  info.insert_after_schedule_id,
                  calendarRows,
                  tournamentData,
                )}
                onChange={(event) => {
                  const next = event.target.value
                  const current = currentCalendarPositionValue(calendarRows, tournamentData)
                  updateInfo('insert_after_schedule_id', next === current ? '' : next)
                }}
              >
                {calendarPositionOptions(calendarRows, {
                  excludeId: calendarRowForTournament(calendarRows, tournamentData)?.id,
                }).map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </SelectInput>
            </Field>
            <Field label="Status" tip={EDIT_TOURNAMENT_TIPS.status}>
              <SelectInput value={info.status} onChange={(event) => updateInfo('status', event.target.value)}>
                <option value="upcoming">Upcoming</option>
                <option value="active">Active</option>
                <option value="complete">Complete</option>
              </SelectInput>
            </Field>
            <Field label="Logo Path" tip={EDIT_TOURNAMENT_TIPS.logoPath}>
              <TextInput value={info.logo_path} onChange={(event) => updateInfo('logo_path', event.target.value)} placeholder="Optional asset path" />
            </Field>
          </FieldGrid>
          <div className="mt-4 space-y-4">
            <ToggleField
              label="Recurring event"
              hint="When on, this tournament returns on a fixed cadence across seasons."
              tip={EDIT_TOURNAMENT_TIPS.recurring}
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
              hint={info.is_recurring ? 'Years between editions (1 = every year)' : 'Turn on Recurring event to edit'}
              tip={EDIT_TOURNAMENT_TIPS.cadence}
            >
              <TextInput
                type="number"
                min="1"
                value={info.recurrence_years}
                disabled={!info.is_recurring}
                onChange={(event) => updateInfo('recurrence_years', event.target.value)}
                placeholder="2"
              />
            </Field>
          </div>
        </Panel>

        <TournamentRulePackSection
          info={info}
          onUpdate={updateInfo}
          inheritedPack={inheritedPack}
        />

        <Panel
          title="Host sites"
          subtitle="Co-hosts for this edition. Tag a stage, or advance the next edition from the host pool."
        >
          <TournamentHostFields
            hostSites={info.host_sites}
            hostPool={info.host_pool}
            stages={stages}
            usesHomeBallparks={info.host_uses_home_ballparks}
            conflictWarning={info.host_conflict_warning}
            isRecurring={info.is_recurring}
            hostRecurrence={info.host_recurrence}
            abbreviation={info.abbreviation}
            onHostSitesChange={(sites) => updateInfo('host_sites', sites)}
            onHostRecurrenceChange={(mode) => updateInfo('host_recurrence', mode)}
          />
        </Panel>

        {usesClubEntrants ? (
          <>
            {tournamentIsLive() ? (
              <StatusBanner
                tone="warning"
                title="Mid-tournament team edits allowed"
                message="You can change club entrants or stage group pins while this event is live. Saving applies the new teams to affected stages and clears those stages' schedules/results. You'll get a confirm dialog on Save."
              />
            ) : null}
            <ClubEntrantsPanel
              tournamentType={info.type}
              mode={clubEntryMode}
              onModeChange={setClubEntryMode}
              leagues={leagues.data || []}
              teams={teams.data || []}
              leagueId={info.league_id}
              attachedLeagueIds={info.attachedLeagueIds}
              onToggleAttachedLeague={toggleAttachedLeague}
              entryRules={entryRules}
              onAddEntryRule={() => setEntryRules((current) => [...current, createEntryRule()])}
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
          </>
        ) : null}

        {usesNationalEntrants ? (
          <NationalEntrantsPanel
            nations={nations.data || []}
            selectedNationIds={selectedNationIds}
            onChange={setSelectedNationIds}
          />
        ) : null}

        <Panel
          title="Stages & rules"
          subtitle="Stage format, structured settings, groups, and advancement between stages. List and Visual edit the same payload."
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
          {stageEditorMode === 'visual' ? (
            <StageGraphBuilder
              stages={stages}
              onStagesChange={setStages}
              qualifierSpots={qualifierSpots}
              berthRecipes={berthRecipes}
              hostSites={info.host_sites}
              onAuthoringChange={applyStageReorderResult}
              reorderDisabled={Boolean(reorderReason)}
              reorderReason={reorderReason}
            />
          ) : (
          <>
          {reorderReason ? <p className="mb-4 text-sm text-slate-400">{reorderReason}</p> : null}
          <div className="space-y-4">
          {stages.map((stage, stageIndex) => {
            const stageNumber = optionalInteger(stage.stage_number) ?? stageIndex + 1
            const formatLabel =
              stageFormatOptions.find((option) => option.value === stage.format)?.label ||
              stage.format ||
              'No format'
            return (
            <StageListCard
              key={stage.id || stage.stage_number}
              title={`Stage ${stageNumber}: ${stage.name?.trim() || 'Untitled'}`}
              subtitle={formatLabel}
              actions={
                <>
                  <StageReorderButtons
                    index={stageIndex}
                    count={stages.length}
                    disabled={Boolean(reorderReason)}
                    onMove={applyStageReorder}
                  />
                  <ActionButton type="button" tone="danger" onClick={() => removeStage(stageIndex)} disabled={stages.length === 1}>
                    Remove stage
                  </ActionButton>
                </>
              }
            >
              <div className="space-y-4">
              <FieldGrid>
                <Field label="Name">
                  <TextInput value={stage.name} onChange={(event) => updateStage(stageIndex, 'name', event.target.value)} />
                </Field>
                <Field label="Format" tip={EDIT_TOURNAMENT_TIPS.stageFormat}>
                  <SelectInput value={stage.format} onChange={(event) => updateStage(stageIndex, 'format', event.target.value)}>
                    {stageFormatOptions.map((option) => (
                      <option key={option.value} value={option.value}>{option.label}</option>
                    ))}
                  </SelectInput>
                </Field>
                <Field label="Status" tip={EDIT_TOURNAMENT_TIPS.stageStatus}>
                  <SelectInput value={stage.status} onChange={(event) => updateStage(stageIndex, 'status', event.target.value)}>
                    {stageStatusOptions.map((option) => (
                      <option key={option.value} value={option.value}>{option.label}</option>
                    ))}
                  </SelectInput>
                </Field>
                <Field label="Current bracket round" tip={EDIT_TOURNAMENT_TIPS.bracketRound}>
                  <TextInput value={stage.current_bracket_round} onChange={(event) => updateStage(stageIndex, 'current_bracket_round', event.target.value)} />
                </Field>
              </FieldGrid>
              <Field label="Stage settings">
                <StageConfigFields
                  format={stage.format}
                  fields={stage.config_fields || defaultConfigFields(stage.format)}
                  onChange={(field, value) => updateStageConfigField(stageIndex, field, value)}
                  onAddRoundBestOf={() => addStageRoundBestOf(stageIndex)}
                  onUpdateRoundBestOf={(rowIndex, field, value) =>
                    updateStageRoundBestOf(stageIndex, rowIndex, field, value)
                  }
                  onRemoveRoundBestOf={(rowIndex) => removeStageRoundBestOf(stageIndex, rowIndex)}
                />
              </Field>
              <div>
                <div className="mb-2 flex items-center justify-between gap-3">
                  <p className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-500">Groups</p>
                  <ActionButton type="button" onClick={() => addStageGroup(stageIndex)}>
                    Add group
                  </ActionButton>
                </div>
                {stage.groups.length ? (
                  stage.groups.map((group, groupIndex) => (
                    <div key={group.id || groupIndex} className="mb-2 flex items-end gap-2">
                      <div className="min-w-0 flex-1">
                        <TextInput
                          value={group.name}
                          onChange={(event) => updateStageGroup(stageIndex, groupIndex, event.target.value)}
                          placeholder="Group name"
                        />
                      </div>
                      <ActionButton type="button" tone="danger" onClick={() => removeStageGroup(stageIndex, groupIndex)}>
                        Remove
                      </ActionButton>
                    </div>
                  ))
                ) : (
                  <div className="rounded-xl border border-dashed border-slate-700/80 bg-slate-950/30 p-3 text-sm text-slate-400">
                    No groups — correct for bracket stages. Pool play and Swiss need at least one named group.
                  </div>
                )}
              </div>
              <div>
                <div className="mb-2 flex items-center justify-between gap-3">
                  <p className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-500">Advancement rules</p>
                  <ActionButton type="button" onClick={() => addAdvancementRule(stageIndex)}>
                    Add advancement rule
                  </ActionButton>
                </div>
                {stage.advancement_rules.length ? (
                  stage.advancement_rules.map((rule, ruleIndex) => (
                    <div key={rule.id || ruleIndex} className="mb-3 space-y-3 rounded-xl border border-slate-800/80 bg-slate-900/60 p-3">
                      <FieldGrid>
                        <Field
                          label="From group"
                          hint="ALL GROUPS or a named pool"
                          tip={EDIT_TOURNAMENT_TIPS.fromGroup}
                        >
                          <SelectInput
                            value={rule.from_group}
                            onChange={(event) => updateAdvancementRule(stageIndex, ruleIndex, 'from_group', event.target.value)}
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
                        <Field label="Qualifier type" tip={EDIT_TOURNAMENT_TIPS.advancementType}>
                          <SelectInput value={rule.qualifier_type} onChange={(event) => updateAdvancementRule(stageIndex, ruleIndex, 'qualifier_type', event.target.value)}>
                            {advancementQualifierTypes.map((type) => (
                              <option key={type} value={type}>{type}</option>
                            ))}
                          </SelectInput>
                        </Field>
                        <Field label="Spots" tip={EDIT_TOURNAMENT_TIPS.advancementSpots}>
                          <TextInput value={rule.spots} onChange={(event) => updateAdvancementRule(stageIndex, ruleIndex, 'spots', event.target.value)} />
                        </Field>
                        <Field label="To stage #" tip={EDIT_TOURNAMENT_TIPS.toStage}>
                          <TextInput value={rule.to_stage} onChange={(event) => updateAdvancementRule(stageIndex, ruleIndex, 'to_stage', event.target.value)} />
                        </Field>
                        <Field label="To group" tip={EDIT_TOURNAMENT_TIPS.toGroup}>
                          <SelectInput
                            value={rule.to_group}
                            onChange={(event) => updateAdvancementRule(stageIndex, ruleIndex, 'to_group', event.target.value)}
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
                      <div className="flex justify-end">
                        <ActionButton type="button" tone="danger" onClick={() => removeAdvancementRule(stageIndex, ruleIndex)}>
                          Remove rule
                        </ActionButton>
                      </div>
                    </div>
                  ))
                ) : (
                  <div className="rounded-xl border border-dashed border-slate-700/80 bg-slate-950/30 p-3 text-sm text-slate-400">
                    No advancement rules yet. Fine for single-stage events.
                  </div>
                )}
              </div>
              </div>
            </StageListCard>
            )
          })}
          </div>
          </>
          )}
        </Panel>

        <Panel
          title="Berth recipes"
          subtitle="Stage champion, finalists, top N, league playoff berths, or a league table with no playoffs."
          followExpandAll={false}
          defaultExpanded={false}
        >
          <BerthRecipesEditor
            recipes={berthRecipes}
            stages={stages}
            seriesOptions={targetSeriesOptions}
            leagues={leagues.data || []}
            onChange={setBerthRecipes}
            onAdd={() => setBerthRecipes((current) => [...current, createBerthRecipe(`recipe-${Date.now()}`)])}
            onRemove={(index) => setBerthRecipes((current) => current.filter((_, recipeIndex) => recipeIndex !== index))}
          />
        </Panel>

        <Panel
          title="Downstream berths"
          subtitle="This edition or next edition of a tournament series — no year field."
          followExpandAll={false}
          defaultExpanded={false}
        >
          {qualifierSpots.length ? (
            qualifierSpots.map((spot, index) => (
              <div key={spot.id || index} className="mb-4 space-y-3 rounded-2xl border border-slate-800/80 bg-slate-950/60 p-4">
                <p className="text-xs text-cyan-300/90">Feeds into → {berthTargetLabel(spot, targetSeriesOptions)}</p>
                <FieldGrid>
                  <Field label="Destination tournament" tip={EDIT_TOURNAMENT_TIPS.berthDestination}>
                    <SelectInput
                      value={spot.target_series_key || TARGET_TOURNAMENT_SELF}
                      onChange={(event) => updateQualifierSpot(index, 'target_series_key', event.target.value)}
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
                    hint="Covers destination editions until this event plays again"
                    tip={EDIT_TOURNAMENT_TIPS.berthEdition}
                  >
                    <SelectInput
                      value={spot.edition || BERTH_EDITION_THIS}
                      onChange={(event) => updateQualifierSpot(index, 'edition', event.target.value)}
                    >
                      <option value={BERTH_EDITION_THIS}>This edition</option>
                      <option value={BERTH_EDITION_NEXT}>Next edition</option>
                    </SelectInput>
                  </Field>
                  <Field label="Qualifier type" tip={EDIT_TOURNAMENT_TIPS.berthType}>
                    <SelectInput value={spot.qualifier_type} onChange={(event) => updateQualifierSpot(index, 'qualifier_type', event.target.value)}>
                      <option value="">Select type</option>
                      {downstreamQualifierTypes.map((type) => (
                        <option key={type} value={type}>{type}</option>
                      ))}
                    </SelectInput>
                  </Field>
                  <Field label="Spots" tip={EDIT_TOURNAMENT_TIPS.berthSpots}>
                    <TextInput value={spot.spots} onChange={(event) => updateQualifierSpot(index, 'spots', event.target.value)} />
                  </Field>
                  <Field label="Notes" className="col-span-full">
                    <TextInput value={spot.notes} onChange={(event) => updateQualifierSpot(index, 'notes', event.target.value)} />
                  </Field>
                </FieldGrid>
                <div className="flex justify-end">
                  <ActionButton type="button" tone="danger" onClick={() => removeQualifierSpot(index)}>
                    Remove berth
                  </ActionButton>
                </div>
              </div>
            ))
          ) : (
            <div className="mb-4 rounded-2xl border border-dashed border-slate-700/80 bg-slate-950/30 p-4 text-sm text-slate-400">
              No downstream berths — add one when this event should send winners to another tournament.
            </div>
          )}
          <ActionButton type="button" onClick={addQualifierSpot}>
            Add downstream berth
          </ActionButton>
        </Panel>

        <div className="edit-tournament-chrome flex flex-wrap items-center justify-end gap-3 border-t border-slate-800/80 pt-4">
          <ActionButton
            type="submit"
            tone="save"
            disabled={saveAction.loading || Boolean(validationError)}
          >
            {saveAction.loading ? 'Saving...' : 'Save changes'}
          </ActionButton>
        </div>
      </form>
      {confirmDialog}
    </div>
    </AuthoringDensity>
  )
}

/**
 * Edit existing tournament authoring page.
 */
function EditTournament() {
  const { tournamentId } = useParams()
  const tournament = useJson(`/api/tournaments/${tournamentId}`, { deps: [tournamentId] })
  const leagues = useJson('/api/leagues')
  const nations = useJson('/api/nations')
  const teams = useJson('/api/teams/picker')
  const tournaments = useJson('/api/tournaments')
  const qualifiers = useJson(`/api/tournaments/${tournamentId}/qualifiers`, { deps: [tournamentId] })
  const [formSeed, setFormSeed] = useState(0)

  if ((tournament.loading || qualifiers.loading) && !tournament.data) {
    return <LoadingState label="Loading tournament editor..." />
  }

  if (tournament.error || qualifiers.error) {
    return <ErrorState error={tournament.error || qualifiers.error} onRetry={() => [tournament, qualifiers].forEach((query) => query.reload())} />
  }

  if (!tournament.data) {
    return <EmptyState title="Tournament missing" description="The requested record could not be found." />
  }

  return (
    <EditTournamentForm
      key={`${tournamentId}-${formSeed}`}
      tournamentId={tournamentId}
      tournamentData={tournament.data}
      leagues={leagues}
      tournaments={tournaments}
      qualifiersData={qualifiers.data || []}
      nations={nations}
      teams={teams}
      onReload={() => {
        tournament.reload()
        qualifiers.reload()
        setFormSeed((value) => value + 1)
      }}
    />
  )
}

export default EditTournament
