/*
 * FILE GUIDE — EntityEdit.jsx
 * What this is: Generic edit form for league, team, player, or nation.
 * What the user sees: Name, colors, quality/prestige, and affiliation fields with save.
 * API endpoints: PATCH /api/leagues/:id, /api/teams/:id, /api/players/:id, /api/nations/:id;
 *   GET /api/nations, GET /api/geography/cities (team country/city catalogs);
 *   GET /api/leagues/:id/divisions + /api/season/state (team division placement, SIM-30);
 *   club rival add/remove via RivalryEditor (SIM-307)
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import AuthoringCreateCloneActions from '../components/AuthoringCreateCloneActions.jsx'
import {
  ActionButton,
  AuthoringDensity,
  Field,
  FieldGrid,
  SelectInput,
  StatusBanner,
  TextInput,
  ToggleField,
} from '../components/AuthoringKit.jsx'
import { authoringChromeClass } from '../lib/authoringChrome.js'
import { RelegationRulesEditor } from '../components/RelegationRulesEditor.jsx'
import { buildRelegationRulesPayload } from '../lib/relegationRulesPayload.js'
import { relegationRulesFromApi } from '../lib/relegationRulesDraft.js'
import { RulePackFields } from '../components/RulePackFields.jsx'
import { rulePackFormFields, rulePackToApi } from '../lib/rulePack.js'
import { HomeVenueFields, citiesFromTeam } from '../components/HomeVenueFields.jsx'
import RivalryEditor from '../components/RivalryEditor.jsx'
import { StandingsBarEditor } from '../components/StandingsBarEditor.jsx'
import { TeamLocationFields } from '../components/TeamLocationFields.jsx'
import { patchJson, useApiAction, useJson } from '../lib/api.js'
import { parseAuthoredStandingsBar, standingsBarError, teamName } from '../lib/format.js'
import { FALLBACK_REGIONS, HARDCODED_LEAGUE_TYPE, regionOptionsFromApi } from '../lib/leagueAuthoring.js'
import { PLAYER_POSITIONS } from '../lib/playerDirectory.js'
import { leagueLockedCreatePath } from '../lib/teamCreate.js'

const PLAYER_BAT_OPTIONS = ['R', 'L', 'S']
const PLAYER_THROW_OPTIONS = ['R', 'L']
const LEAGUE_TYPE_OPTIONS = [HARDCODED_LEAGUE_TYPE, 'Winter', 'Independent', 'Amateur', 'Minor']
const LEAGUE_LEVEL_OPTIONS = ['1', '2', '3', '4', '5', '6', 'None']
const PRESTIGE_OPTIONS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '10']

function selectOptionsWithCurrent(options, current) {
  const value = current == null || current === '' ? '' : String(current)
  if (!value || options.includes(value)) return options
  return [...options, value]
}

/**
 * Trim string or return undefined if empty.
 */
function cleanText(value) {
  const trimmed = value?.trim()
  return trimmed || undefined
}

/**
 * Parse integer from form input, undefined if blank, null if invalid.
 */
function optionalInteger(value) {
  if (value === '' || value === null || value === undefined) {
    return undefined
  }
  const parsed = Number.parseInt(String(value), 10)
  return Number.isFinite(parsed) ? parsed : undefined
}

const ENTITY_CONFIG = {
  team: {
    label: 'Team',
    param: 'teamId',
    api: (id) => `/api/teams/${id}`,
    viewPath: (id) => `/teams/${id}`,
    listPath: '/teams',
    getTitle: (data) => teamName(data),
    fromData: (data) => ({
      name: data?.name || '',
      nick_name: data?.nick_name || '',
      abbreviation: data?.abbreviation || '',
      country: data?.country || '',
      city: data?.city || '',
      cities: citiesFromTeam(data),
      ballpark_ids: Array.isArray(data?.ballpark_ids) ? data.ballpark_ids : [],
      home_venue_policy: data?.home_venue_policy || 'own',
      league_id: data.league_id ? String(data.league_id) : '',
      subleague_id: data.subleague_id != null ? String(data.subleague_id) : '',
      division_id: data.division_id != null ? String(data.division_id) : '',
      logo_path: data.logo_path || '',
      color_primary: data.color_primary || '',
      color_secondary: data.color_secondary || '',
      standings_bar: parseAuthoredStandingsBar(data?.standings_bar),
      is_national: Boolean(data?.is_national),
      nation_id: data?.nation_id ?? null,
      baseball_quality: data?.baseball_quality != null ? String(data.baseball_quality) : '0',
      ai_update_bq: data?.ai_update_bq !== false,
      parent_team_id: data?.parent_team_id ? String(data.parent_team_id) : '',
    }),
    buildPayload: (form, options = {}) => {
      const payload = {
        name: cleanText(form.name),
        nick_name: cleanText(form.nick_name),
        abbreviation: cleanText(form.abbreviation),
        country: cleanText(form.country),
        league_id: form.league_id ? Number(form.league_id) : null,
        logo_path: cleanText(form.logo_path),
        color_primary: cleanText(form.color_primary),
        color_secondary: cleanText(form.color_secondary),
        standings_bar: parseAuthoredStandingsBar(form.standings_bar),
      }
      if (form.is_national) {
        payload.city = cleanText(form.city)
        payload.baseball_quality = optionalInteger(form.baseball_quality)
        payload.ai_update_bq = Boolean(form.ai_update_bq)
      } else {
        payload.home_venue_policy = form.home_venue_policy || 'own'
        payload.cities = form.home_venue_policy === 'own' ? form.cities || [] : []
        payload.ballpark_ids = form.home_venue_policy === 'own' ? form.ballpark_ids || [] : []
        payload.city =
          form.home_venue_policy === 'own' ? (form.cities || []).filter(Boolean).join(' / ') : ''
        payload.parent_team_id = form.parent_team_id ? Number(form.parent_team_id) : null
      }
      // Placement is offseason-only; omit outside offseason so branding still saves.
      if (options.includePlacement) {
        payload.division_id = form.division_id ? Number(form.division_id) : null
      }
      return payload
    },
    validate: (form) => {
      if (!cleanText(form.name)) return 'Team name is required.'
      if (!cleanText(form.abbreviation)) return 'Abbreviation is required.'
      if (!form.is_national && (form.home_venue_policy || 'own') === 'own' && !(form.cities || []).length) {
        return 'Add at least one home city, or choose opponent stadiums or a neutral site.'
      }
      if (form.is_national) {
        const quality = optionalInteger(form.baseball_quality)
        if (quality == null || quality < 0 || quality > 6) {
          return 'Baseball quality must be between 0 and 6.'
        }
      }
      return standingsBarError(form.standings_bar)
    },
  },
  league: {
    label: 'League',
    param: 'leagueId',
    api: (id) => `/api/leagues/${id}`,
    viewPath: (id) => `/leagues/${id}`,
    listPath: '/leagues',
    getTitle: (data) => data.name,
    fromData: (data) => ({
      name: data.name || '',
      abbreviation: data.abbreviation || '',
      region: data.region || '',
      type: data.type || '',
      level: data.level ?? '',
      prestige: data.prestige != null ? String(data.prestige) : '5',
      ...rulePackFormFields(data),
      logo_path: data.logo_path || '',
      color_primary: data.color_primary || '',
      color_secondary: data.color_secondary || '',
    }),
    buildPayload: (form) => ({
      name: cleanText(form.name),
      abbreviation: cleanText(form.abbreviation),
      region: cleanText(form.region),
      type: cleanText(form.type),
      level: cleanText(form.level),
      prestige: optionalInteger(form.prestige),
      ...rulePackToApi(form),
      logo_path: cleanText(form.logo_path),
      color_primary: cleanText(form.color_primary),
      color_secondary: cleanText(form.color_secondary),
    }),
    validate: (form) => {
      if (!cleanText(form.name)) return 'League name is required.'
      if (!cleanText(form.abbreviation)) return 'Abbreviation is required.'
      const prestige = optionalInteger(form.prestige)
      if (prestige != null && (prestige < 1 || prestige > 10)) return 'Prestige must be between 1 and 10.'
      return null
    },
  },
  nation: {
    label: 'Nation',
    param: 'nationId',
    api: (id) => `/api/nations/${id}`,
    viewPath: (id) => `/nations/${id}`,
    listPath: '/nations',
    getTitle: (data) => data.name,
    fromData: (data) => ({
      name: data.name || '',
      abbreviation: data.abbreviation || '',
      baseball_quality: data.baseball_quality != null ? String(data.baseball_quality) : '0',
      ai_update_bq: data?.ai_update_bq !== false,
    }),
    buildPayload: (form) => ({
      name: cleanText(form.name),
      abbreviation: cleanText(form.abbreviation),
      baseball_quality: optionalInteger(form.baseball_quality),
      ai_update_bq: Boolean(form.ai_update_bq),
    }),
    validate: (form) => {
      if (!cleanText(form.name)) return 'Nation name is required.'
      const quality = optionalInteger(form.baseball_quality)
      if (quality == null || quality < 0 || quality > 6) {
        return 'Baseball quality must be between 0 and 6.'
      }
      return null
    },
  },
  player: {
    label: 'Player',
    param: 'playerId',
    api: (id) => `/api/players/${id}`,
    viewPath: (id) => `/players/${id}`,
    listPath: '/players',
    getTitle: (data) => data.name,
    fromData: (data) => ({
      name: data.name || '',
      team_id: data.team_id ? String(data.team_id) : '',
      position: data.position || '',
      age: data.age ?? '',
      bats: data.bats || '',
      throws: data.throws || '',
      is_active: Boolean(data.is_active),
      retired_season: data.retired_season ?? '',
    }),
    buildPayload: (form) => ({
      name: cleanText(form.name),
      team_id: form.team_id ? Number(form.team_id) : null,
      position: cleanText(form.position),
      age: optionalInteger(form.age),
      bats: cleanText(form.bats),
      throws: cleanText(form.throws),
      is_active: form.is_active,
      retired_season: form.retired_season === '' ? null : optionalInteger(form.retired_season),
    }),
    validate: (form) => {
      if (!cleanText(form.name)) return 'Player name is required.'
      return null
    },
  },
}

/**
 * React component: Entity Edit Form.
 */
function EntityEditForm({ entity, config, data, id, onSaved }) {
  const leagues = useJson(entity === 'team' || entity === 'player' || entity === 'league' ? '/api/leagues' : null)
  const teams = useJson(entity === 'player' ? '/api/teams/picker' : null)
  const ownerPicker = useJson(entity === 'team' ? '/api/teams/picker' : null)
  const seasonQuery = useJson(entity === 'team' ? '/api/season/state' : null)
  const regionsQuery = useJson(entity === 'league' ? '/api/regions' : null)
  const [form, setForm] = useState(() => config.fromData(data))
  const rulesQuery = useJson(entity === 'league' ? `/api/leagues/${id}/relegation-rules` : null, {
    deps: [id],
  })
  const teamLeagueId = entity === 'team' ? form.league_id : ''
  const divisionsQuery = useJson(
    entity === 'league' || (entity === 'team' && teamLeagueId)
      ? `/api/leagues/${entity === 'team' ? teamLeagueId : id}/divisions`
      : null,
    {
      deps: [entity === 'team' ? teamLeagueId : id],
    },
  )
  const tournamentsQuery = useJson(entity === 'league' ? '/api/tournaments' : null)
  const [relegationRules, setRelegationRules] = useState([])
  const [notice, setNotice] = useState('')
  const saveAction = useApiAction((payload) => patchJson(config.api(id), payload))

  const validationError = useMemo(() => config.validate(form), [config, form])

  const isOffseason = Boolean(seasonQuery.data?.is_offseason ?? seasonQuery.data?.current_phase === 'offseason')
  const placementEditable = entity === 'team' && !form.is_national && Boolean(form.league_id) && isOffseason

  const teamDivisionOptions = useMemo(() => {
    const divisions = divisionsQuery.data?.divisions || []
    return divisions.map((division) => ({
      id: division.id,
      label: division.subleague_name ? `${division.subleague_name} — ${division.name}` : division.name,
    }))
  }, [divisionsQuery.data])

  const regionSelectOptions = useMemo(() => {
    const fromApi = regionOptionsFromApi(regionsQuery.data || [])
    return {
      mapRegionOptions: fromApi.mapRegionOptions?.length ? fromApi.mapRegionOptions : FALLBACK_REGIONS,
      customRegionOptions: fromApi.customRegionOptions || [],
      countryOptions: fromApi.countryOptions || [],
    }
  }, [regionsQuery.data])

  const structure = useMemo(() => {
    const divisions = divisionsQuery.data?.divisions || []
    const bySub = {}
    for (const division of divisions) {
      const subName = division.subleague_name || 'Main'
      if (!bySub[subName]) {
        bySub[subName] = { name: subName, divisions: [] }
      }
      bySub[subName].divisions.push({ name: division.name })
    }
    return Object.values(bySub)
  }, [divisionsQuery.data])

  const [seenRulesSource, setSeenRulesSource] = useState(null)
  const [seenRulesLeagues, setSeenRulesLeagues] = useState(null)
  if (
    entity === 'league' &&
    rulesQuery.data &&
    (rulesQuery.data !== seenRulesSource || leagues.data !== seenRulesLeagues)
  ) {
    setSeenRulesSource(rulesQuery.data)
    setSeenRulesLeagues(leagues.data)
    setRelegationRules(relegationRulesFromApi(rulesQuery.data, leagues.data || []))
  }

  if (entity === 'team' && form.league_id && !divisionsQuery.loading && divisionsQuery.data) {
    const validIds = new Set((divisionsQuery.data.divisions || []).map((division) => String(division.id)))
    if (form.division_id && !validIds.has(form.division_id)) {
      setForm((current) => ({ ...current, division_id: '' }))
    }
  }

  function updateField(key, value) {
    setForm((current) => {
      const next = { ...current, [key]: value }
      if (key === 'league_id' && value !== current.league_id) {
        next.division_id = ''
      }
      return next
    })
  }

  async function handleSave() {
    if (validationError) {
      return
    }
    setNotice('')
    try {
      const payload = config.buildPayload(form, { includePlacement: placementEditable })
      if (entity === 'league') {
        payload.relegation_rules = buildRelegationRulesPayload(relegationRules, {
          leagues: leagues.data || [],
          structure,
        })
      }
      await saveAction.execute(payload)
      setNotice('Changes saved.')
      onSaved()
    } catch {
      setNotice('')
    }
  }

  return (
    <div className="space-y-6">
      {saveAction.error ? <StatusBanner tone="error" title="Save failed" message={saveAction.error.message} /> : null}
      {notice ? <StatusBanner tone="success" title="Saved" message={notice} /> : null}

      <Panel
        title="Edit fields"
        subtitle={
          entity === 'team' && data?.is_national
            ? 'Update national team branding and baseball quality (talent max pot).'
            : `Update ${config.label.toLowerCase()} metadata and save.`
        }
      >
        <FieldGrid>
          <Field label="Name">
            <TextInput value={form.name} onChange={(event) => updateField('name', event.target.value)} />
          </Field>

          {entity === 'team' ? (
            <>
              <Field label="Nickname">
                <TextInput value={form.nick_name} onChange={(event) => updateField('nick_name', event.target.value)} />
              </Field>
              <Field label="Abbreviation">
                <TextInput value={form.abbreviation} onChange={(event) => updateField('abbreviation', event.target.value)} />
              </Field>
              {form.is_national ? (
                <>
                  <Field label="Baseball quality (0–6)" hint="Stored tier you set in the editor.">
                    <SelectInput
                      value={form.baseball_quality}
                      onChange={(event) => updateField('baseball_quality', event.target.value)}
                    >
                      <option value="0">0 — Non-Existent (max pot 20)</option>
                      <option value="1">1 — Poor (max pot 30)</option>
                      <option value="2">2 — Bad (max pot 40)</option>
                      <option value="3">3 — Average (max pot 50)</option>
                      <option value="4">4 — Good (max pot 60)</option>
                      <option value="5">5 — Great (max pot 70)</option>
                      <option value="6">6 — Elite (max pot 80)</option>
                    </SelectInput>
                  </Field>
                  <ToggleField
                    label="Let AI update BQ"
                    hint="When on, offseason auto-adjust can overwrite stored quality. When off, your manual value stays sticky."
                    checked={Boolean(form.ai_update_bq)}
                    onChange={(value) => updateField('ai_update_bq', value)}
                  />
                </>
              ) : null}
              {!form.is_national ? (
                <HomeVenueFields
                  country={form.country}
                  cities={form.cities}
                  policy={form.home_venue_policy}
                  ballparkIds={form.ballpark_ids}
                  onCountryChange={(value) => updateField('country', value)}
                  onCitiesChange={(cities) => updateField('cities', cities)}
                  onPolicyChange={(value) => updateField('home_venue_policy', value)}
                  onBallparkIdsChange={(ballpark_ids) => updateField('ballpark_ids', ballpark_ids)}
                />
              ) : (
                <TeamLocationFields
                  country={form.country}
                  city={form.city}
                  onCountryChange={(value) => updateField('country', value)}
                  onCityChange={(value) => updateField('city', value)}
                  countryHint="National team country from the nation catalog."
                  cityHint="Home city for the national side."
                />
              )}
              {!form.is_national ? (
                <Field label="League">
                  <SelectInput value={form.league_id} onChange={(event) => updateField('league_id', event.target.value)}>
                    <option value="">Independent</option>
                    {(leagues.data || []).map((league) => (
                      <option key={league.id} value={league.id}>
                        {league.name}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
              ) : null}
              {!form.is_national && form.league_id ? (
                <>
                  <Field
                    label="Division"
                    hint={
                      placementEditable
                        ? 'Subleague is set from the division. Placement saves only during offseason.'
                        : 'Division placement can only be edited during the offseason.'
                    }
                  >
                    <SelectInput
                      value={form.division_id}
                      onChange={(event) => updateField('division_id', event.target.value)}
                      disabled={!placementEditable || divisionsQuery.loading}
                    >
                      <option value="">Unassigned</option>
                      {teamDivisionOptions.map((option) => (
                        <option key={option.id} value={option.id}>
                          {option.label}
                        </option>
                      ))}
                    </SelectInput>
                  </Field>
                  {!isOffseason && seasonQuery.data ? (
                    <div className="col-span-full">
                      <StatusBanner
                        tone="warning"
                        title="Division placement locked outside offseason"
                        message="Advance into offseason to change division or subleague placement. Branding and league affiliation can still be saved."
                      />
                    </div>
                  ) : null}
                </>
              ) : null}
              {!form.is_national ? (
                <Field
                  label="Owner"
                  hint="Another club can own this one. The owner can be in any league, including this one."
                >
                  <SelectInput
                    value={form.parent_team_id || ''}
                    onChange={(event) => updateField('parent_team_id', event.target.value)}
                  >
                    <option value="">No owner</option>
                    {(ownerPicker.data || [])
                      .filter((club) => String(club.id) !== String(id))
                      .map((club) => (
                        <option key={club.id} value={club.id}>
                          {teamName(club)}
                          {club.league_abbreviation ? ` (${club.league_abbreviation})` : ''}
                        </option>
                      ))}
                  </SelectInput>
                </Field>
              ) : null}
              <Field label="Logo path">
                <TextInput value={form.logo_path} onChange={(event) => updateField('logo_path', event.target.value)} />
              </Field>
              <Field label="Primary color">
                <TextInput value={form.color_primary} onChange={(event) => updateField('color_primary', event.target.value)} />
              </Field>
              <Field label="Secondary color">
                <TextInput value={form.color_secondary} onChange={(event) => updateField('color_secondary', event.target.value)} />
              </Field>
            </>
          ) : null}

          {entity === 'league' ? (
            <>
              <Field label="Abbreviation">
                <TextInput value={form.abbreviation} onChange={(event) => updateField('abbreviation', event.target.value)} />
              </Field>
              <Field label="Region">
                <SelectInput value={form.region} onChange={(event) => updateField('region', event.target.value)}>
                  <option value="">Select a region or country</option>
                  {form.region &&
                  ![
                    ...regionSelectOptions.mapRegionOptions,
                    ...regionSelectOptions.customRegionOptions,
                    ...regionSelectOptions.countryOptions,
                  ].includes(form.region) ? (
                    <optgroup label="Current">
                      <option value={form.region}>{form.region}</option>
                    </optgroup>
                  ) : null}
                  <optgroup label="World regions">
                    {regionSelectOptions.mapRegionOptions.map((region) => (
                      <option key={`region-${region}`} value={region}>
                        {region}
                      </option>
                    ))}
                  </optgroup>
                  {regionSelectOptions.customRegionOptions.length ? (
                    <optgroup label="Custom regions">
                      {regionSelectOptions.customRegionOptions.map((region) => (
                        <option key={`custom-${region}`} value={region}>
                          {region}
                        </option>
                      ))}
                    </optgroup>
                  ) : null}
                  {regionSelectOptions.countryOptions.length ? (
                    <optgroup label="Countries (single-country leagues)">
                      {regionSelectOptions.countryOptions.map((country) => (
                        <option key={`country-${country}`} value={country}>
                          {country}
                        </option>
                      ))}
                    </optgroup>
                  ) : null}
                </SelectInput>
              </Field>
              <Field label="Type">
                <SelectInput value={form.type} onChange={(event) => updateField('type', event.target.value)}>
                  {selectOptionsWithCurrent(LEAGUE_TYPE_OPTIONS, form.type).map((type) => (
                    <option key={type} value={type}>
                      {type}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <Field label="Level">
                <SelectInput value={form.level} onChange={(event) => updateField('level', event.target.value)}>
                  <option value="">Not set</option>
                  {selectOptionsWithCurrent(LEAGUE_LEVEL_OPTIONS, form.level).map((level) => (
                    <option key={level} value={level}>
                      {level}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <Field label="Prestige (1–10)">
                <SelectInput value={form.prestige} onChange={(event) => updateField('prestige', event.target.value)}>
                  {selectOptionsWithCurrent(PRESTIGE_OPTIONS, form.prestige).map((prestige) => (
                    <option key={prestige} value={prestige}>
                      {prestige}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <div className="col-span-full">
                <Panel
                  title="Rule pack"
                  subtitle="Innings, DH, ghost runner, and mercy. Open this only when you want to change the defaults."
                  followExpandAll={false}
                  defaultExpanded={false}
                >
                  <RulePackFields values={form} onUpdate={updateField} />
                </Panel>
              </div>
              <Field label="Logo path">
                <TextInput value={form.logo_path} onChange={(event) => updateField('logo_path', event.target.value)} />
              </Field>
            </>
          ) : null}

          {entity === 'nation' ? (
            <>
              <Field label="Abbreviation">
                <TextInput value={form.abbreviation} onChange={(event) => updateField('abbreviation', event.target.value)} />
              </Field>
              <Field label="Baseball quality (0–6)" hint="Stored tier you set in the editor.">
                <SelectInput
                  value={form.baseball_quality}
                  onChange={(event) => updateField('baseball_quality', event.target.value)}
                >
                  <option value="0">0 — Non-Existent (max pot 20)</option>
                  <option value="1">1 — Poor (max pot 30)</option>
                  <option value="2">2 — Bad (max pot 40)</option>
                  <option value="3">3 — Average (max pot 50)</option>
                  <option value="4">4 — Good (max pot 60)</option>
                  <option value="5">5 — Great (max pot 70)</option>
                  <option value="6">6 — Elite (max pot 80)</option>
                </SelectInput>
              </Field>
              <ToggleField
                label="Let AI update BQ"
                hint="When on, offseason auto-adjust can overwrite stored quality. When off, your manual value stays sticky."
                checked={Boolean(form.ai_update_bq)}
                onChange={(value) => updateField('ai_update_bq', value)}
              />
            </>
          ) : null}

          {entity === 'player' ? (
            <>
              <Field label="Position">
                <SelectInput value={form.position} onChange={(event) => updateField('position', event.target.value)}>
                  <option value="">Select position</option>
                  {selectOptionsWithCurrent(PLAYER_POSITIONS, form.position).map((position) => (
                    <option key={position} value={position}>
                      {position}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <Field label="Team">
                <SelectInput value={form.team_id} onChange={(event) => updateField('team_id', event.target.value)}>
                  <option value="">Free agent</option>
                  {(teams.data || []).map((team) => (
                    <option key={team.id} value={team.id}>
                      {team.abbreviation || teamName(team)}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <Field label="Age">
                <TextInput value={form.age} onChange={(event) => updateField('age', event.target.value)} />
              </Field>
              <Field label="Bats">
                <SelectInput value={form.bats} onChange={(event) => updateField('bats', event.target.value)}>
                  <option value="">Select</option>
                  {selectOptionsWithCurrent(PLAYER_BAT_OPTIONS, form.bats).map((hand) => (
                    <option key={hand} value={hand}>
                      {hand}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <Field label="Throws">
                <SelectInput value={form.throws} onChange={(event) => updateField('throws', event.target.value)}>
                  <option value="">Select</option>
                  {selectOptionsWithCurrent(PLAYER_THROW_OPTIONS, form.throws).map((hand) => (
                    <option key={hand} value={hand}>
                      {hand}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <ToggleField label="Active" checked={form.is_active} onChange={(value) => updateField('is_active', value)} />
              <Field label="Retired season">
                <TextInput value={form.retired_season} onChange={(event) => updateField('retired_season', event.target.value)} />
              </Field>
            </>
          ) : null}
        </FieldGrid>

        {entity === 'team' ? (
          <div className="mt-3">
            <Panel
              title="Standings bar"
              subtitle="Stripe colors for standings rows. Open this only when you want a custom bar."
              followExpandAll={false}
              defaultExpanded={false}
            >
              <StandingsBarEditor
                abbreviation={form.abbreviation}
                name={form.name}
                logoPath={form.logo_path}
                colorPrimary={form.color_primary}
                colorSecondary={form.color_secondary}
                value={form.standings_bar}
                onChange={(standingsBar) => updateField('standings_bar', standingsBar)}
              />
            </Panel>
          </div>
        ) : null}

        <div className="mt-4 flex flex-wrap gap-3">
          <ActionButton tone="save" onClick={handleSave} disabled={Boolean(validationError) || saveAction.loading}>
            {saveAction.loading ? 'Saving…' : 'Save changes'}
          </ActionButton>
          {validationError ? <p className="text-sm text-rose-300">{validationError}</p> : null}
        </div>
      </Panel>

      {entity === 'league' ? (
        <Panel
          title="Promotion / Relegation"
          subtitle="Edit automatic moves and tournament-backed playoff rules. Saving replaces all rules for this league."
        >
          {rulesQuery.loading && !rulesQuery.data ? (
            <p className="text-sm text-slate-400">Loading rules…</p>
          ) : (
            <RelegationRulesEditor
              rules={relegationRules}
              onChange={setRelegationRules}
              leagues={leagues.data || []}
              tournaments={tournamentsQuery.data || []}
              structure={structure}
              currentLeagueId={id}
              allowCreateTournament
            />
          )}
        </Panel>
      ) : null}

      <div className="flex flex-wrap gap-3 border-t border-slate-800/80 pt-4">
        <ActionButton tone="save" onClick={handleSave} disabled={Boolean(validationError) || saveAction.loading}>
          {saveAction.loading ? 'Saving…' : 'Save changes'}
        </ActionButton>
        {validationError ? <p className="text-sm text-rose-300">{validationError}</p> : null}
      </div>
    </div>
  )
}

/**
 * Generic league/team/player edit page.
 */
function EntityEdit({ entity }) {
  const config = ENTITY_CONFIG[entity]
  const params = useParams()
  const id = params[config.param]
  const query = useJson(config.api(id), { deps: [id] })
  const [formSeed, setFormSeed] = useState(0)

  if (query.loading && !query.data) {
    return <LoadingState label={`Loading ${config.label.toLowerCase()} editor...`} />
  }

  if (query.error) {
    return <ErrorState error={query.error} onRetry={query.reload} />
  }

  if (!query.data) {
    return <EmptyState title={`${config.label} missing`} description="The requested record could not be found." />
  }

  return (
    <AuthoringDensity>
    <div className="space-y-4">
      <PageHeader
        eyebrow={`Edit ${config.label}`}
        title={config.getTitle(query.data)}
        subtitle={`Update ${config.label.toLowerCase()} profile fields.`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {entity === 'nation' ? (
              <AuthoringCreateCloneActions
                createTo="/nations/create"
                cloneTo={`/nations/create?cloneFrom=${id}`}
              />
            ) : null}
            {entity === 'player' ? (
              <AuthoringCreateCloneActions
                createTo="/players/create"
                cloneTo={`/players/create?cloneFrom=${id}`}
              />
            ) : null}
            {entity === 'team' ? (
              <>
                <AuthoringCreateCloneActions
                  createTo={
                    query.data.league_id
                      ? leagueLockedCreatePath(query.data.league_id)
                      : '/teams/new'
                  }
                  cloneTo={`/teams/new?cloneFrom=${id}`}
                  createLabel="Add team"
                />
                <Link to="/franchise-map?mode=realignment" className={authoringChromeClass('default')}>
                  Relocate
                </Link>
              </>
            ) : null}
            <Link
              to={typeof config.viewPath === 'function' ? config.viewPath(id, query.data) : config.viewPath}
              className={authoringChromeClass('view')}
            >
              View {config.label.toLowerCase()}
            </Link>
          </div>
        }
      />

      <EntityEditForm
        key={`${entity}-${id}-${formSeed}`}
        entity={entity}
        config={config}
        data={query.data}
        id={id}
        onSaved={() => {
          query.reload()
          setFormSeed((value) => value + 1)
        }}
      />

      {entity === 'team' && !query.data.is_national ? <RivalryEditor teamId={id} /> : null}

      <div className="flex flex-wrap gap-3">
        <Link to={config.viewPath(id)} className={authoringChromeClass('view')}>
          Back to detail
        </Link>
        <Link to={config.listPath} className={authoringChromeClass('view')}>
          Back to list
        </Link>
      </div>
    </div>
    </AuthoringDensity>
  )
}

export default EntityEdit
