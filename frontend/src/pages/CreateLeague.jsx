/*
 * FILE GUIDE — CreateLeague.jsx
 * What this is: Form to create a league manually or from CSV.
 * What the user sees: League structure builder with divisions, teams, and playoffs.
 * API endpoints: POST /api/leagues, /api/leagues/import-csv, GET /api/regions (regions + countries),
 *   GET /api/nations, GET /api/geography/cities, GET /api/leagues/:id/clone-template
 */
// --- Section: Imports ---
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import {
  ActionButton,
  AuthoringDensity,
  AuthoringErrorBoundary,
  AuthoringGuideRail,
  AuthoringPageGrid,
  ExampleBlock,
  Field,
  HelpCallout,
  HelpList,
  HelpPanel,
  HelpText,
  JsonPreview,
  SectionNavigator,
  StatPill,
  StatPillGrid,
  StatusBanner,
  TextAreaInput,
  ToggleField,
} from '../components/AuthoringKit.jsx'
import {
  BasicInfoSection,
  PlayoffsSection,
  ScheduleSection,
  StructureSection,
  TeamsSection,
} from '../components/league-authoring/index.js'
import {
  RelegationRulesEditor,
} from '../components/RelegationRulesEditor.jsx'
import { getJson, postJson, useApiAction, useJson } from '../lib/api.js'
import { rulePackFormFields } from '../lib/rulePack.js'
import { clearAuthoringDraft, readAuthoringDraft, writeAuthoringDraft } from '../lib/authoringDraft.js'
import { AUTHORING_LEAGUE_DRAFT_KEY } from '../lib/storageKeys.js'
import {
  CREATE_LEAGUE_SECTIONS,
  applyScheduleUpdate,
  buildLeaguePayload,
  cleanText,
  countDivisions,
  countSubleagues,
  createDivision,
  createSubleague,
  createTeam,
  defaultBasicState,
  defaultPlayoffMode,
  defaultPlayoffsState,
  defaultScheduleState,
  formFromLeagueCloneTemplate,
  getDefaultPlacement,
  hasStartedTeam,
  normalizeStructure,
  playoffFieldSize as computePlayoffFieldSize,
  regionOptionsFromApi,
  teamsFromCloneTemplate,
  suggestedWildcardSpots,
  validateLeagueForm,
} from '../lib/leagueAuthoring.js'

// --- Section: Constants ---
const DRAFT_STORAGE_KEY = AUTHORING_LEAGUE_DRAFT_KEY

/**
 * Create new league authoring page.
 */
function CreateLeague() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const cloneFrom = searchParams.get('cloneFrom')
  const savedDraft = useMemo(
    () => (cloneFrom ? null : readAuthoringDraft(DRAFT_STORAGE_KEY)),
    [cloneFrom],
  )
  const regionsQuery = useJson('/api/regions')
  const worldRules = useJson('/api/world/rule-pack')
  const leaguesQuery = useJson('/api/leagues')
  const tournamentsQuery = useJson('/api/tournaments')
  const { mapRegionOptions, customRegionOptions, countryOptions } = useMemo(
    () => regionOptionsFromApi(regionsQuery.data),
    [regionsQuery.data],
  )

  const [basic, setBasic] = useState(() => savedDraft?.basic ?? defaultBasicState())
  const [schedule, setSchedule] = useState(() => savedDraft?.schedule ?? defaultScheduleState())
  const [subleagues, setSubleagues] = useState(() => savedDraft?.subleagues ?? [createSubleague('')])
  const [playoffs, setPlayoffs] = useState(() => savedDraft?.playoffs ?? defaultPlayoffsState())
  const [teams, setTeams] = useState(() => savedDraft?.teams ?? [createTeam()])
  const [relegationRules, setRelegationRules] = useState(() => savedDraft?.relegationRules ?? [])
  const [csvText, setCsvText] = useState(() => savedDraft?.csvText ?? '')
  const [notice, setNotice] = useState(null)
  const [draftRestored] = useState(() => Boolean(savedDraft))
  const [copyClubs, setCopyClubs] = useState(false)
  const [cloneReady, setCloneReady] = useState(false)
  const worldRulesSeeded = useRef(Boolean(savedDraft?.basic) || Boolean(cloneFrom))
  const cloneApplied = useRef(false)
  const placeholderTeamsRef = useRef(null)
  const copiedTeamsRef = useRef(null)
  const cloneTemplate = useJson(cloneFrom ? `/api/leagues/${cloneFrom}/clone-template` : null, {
    enabled: Boolean(cloneFrom),
    deps: [cloneFrom],
  })

  useEffect(() => {
    if (worldRulesSeeded.current || !worldRules.data?.pack) return
    worldRulesSeeded.current = true
    setBasic((current) => ({ ...current, ...rulePackFormFields(worldRules.data.pack) }))
  }, [worldRules.data])

  useEffect(() => {
    if (!cloneFrom || !cloneTemplate.data || cloneApplied.current) return
    cloneApplied.current = true
    const form = formFromLeagueCloneTemplate(cloneTemplate.data)
    placeholderTeamsRef.current = form.teams
    setBasic(form.basic)
    setSchedule(form.schedule)
    setSubleagues(form.subleagues)
    setPlayoffs(form.playoffs)
    setTeams(form.teams)
    setRelegationRules(form.relegationRules)
    setCloneReady(true)
  }, [cloneFrom, cloneTemplate.data])

  const createLeagueAction = useApiAction((payload) => postJson('/api/leagues', payload))
  const importLeagueAction = useApiAction((payload) => postJson('/api/leagues/import-csv', payload))

  const structure = useMemo(() => normalizeStructure(subleagues, basic.abbreviation), [subleagues, basic.abbreviation])
  const divisionTotal = useMemo(() => countDivisions(structure), [structure])
  const subleagueTotal = useMemo(() => countSubleagues(structure), [structure])
  const placementOptions = useMemo(
    () =>
      structure.map((subleague) => ({
        subleague: subleague.name,
        divisions: subleague.divisions.map((division) => division.name),
      })),
    [structure],
  )
  const regionCountry = countryOptions.includes(basic.region) ? basic.region : ''
  const teamsForPayload = useMemo(
    () =>
      regionCountry
        ? teams.map((team) =>
            hasStartedTeam(team) && !cleanText(team.country) ? { ...team, country: regionCountry } : team,
          )
        : teams,
    [regionCountry, teams],
  )
  const payloadPreview = useMemo(
    () =>
      buildLeaguePayload({
        basic,
        schedule,
        subleagues,
        teams: teamsForPayload,
        playoffs,
        relegationRules,
        leagues: leaguesQuery.data || [],
      }),
    [basic, schedule, subleagues, teamsForPayload, playoffs, relegationRules, leaguesQuery.data],
  )
  const playoffFieldSize = useMemo(() => computePlayoffFieldSize(playoffs, divisionTotal), [playoffs, divisionTotal])
  const activeTeamCount = useMemo(() => teams.filter(hasStartedTeam).length, [teams])
  const readinessChecks = useMemo(
    () => [
      {
        label: 'League identity',
        ok: Boolean(cleanText(basic.name) && cleanText(basic.abbreviation) && cleanText(basic.region)),
        detail: 'Name, abbreviation, and region',
      },
      {
        label: 'Structure',
        ok: divisionTotal > 0 && subleagueTotal > 0,
        detail: `${subleagueTotal} subleague${subleagueTotal === 1 ? '' : 's'}, ${divisionTotal} division${divisionTotal === 1 ? '' : 's'}`,
      },
      {
        label: 'Active teams',
        ok: activeTeamCount > 0,
        detail: `${activeTeamCount} started`,
      },
      {
        label: 'Playoffs',
        ok: !playoffs.enabled || Boolean(playoffFieldSize),
        detail: playoffs.enabled ? `Field of ${playoffFieldSize || '—'}` : 'Off',
      },
    ],
    [basic.name, basic.abbreviation, basic.region, divisionTotal, subleagueTotal, activeTeamCount, playoffs.enabled, playoffFieldSize],
  )

  useEffect(() => {
    const timer = globalThis.setTimeout(() => {
      writeAuthoringDraft(DRAFT_STORAGE_KEY, {
        basic,
        schedule,
        subleagues,
        teams,
        playoffs,
        relegationRules,
        csvText,
      })
    }, 500)
    return () => globalThis.clearTimeout(timer)
  }, [basic, schedule, subleagues, teams, playoffs, relegationRules, csvText])

  function updateBasic(field, value) {
    setBasic((current) => ({ ...current, [field]: value }))
  }

  function updateSchedule(field, value) {
    setSchedule((current) => applyScheduleUpdate(current, field, value))
  }

  function updatePlayoffs(field, value) {
    setPlayoffs((current) => ({ ...current, [field]: value }))
  }

  function enablePlayoffs(enabled) {
    setPlayoffs((current) => {
      const mode = defaultPlayoffMode(structure)
      return {
        ...current,
        enabled,
        mode,
        wildcard_spots: String(suggestedWildcardSpots(divisionTotal)),
      }
    })
  }

  function addSubleague() {
    setSubleagues((current) => [...current, createSubleague(`Subleague ${current.length + 1}`)])
  }

  function updateSubleagueName(subleagueId, value) {
    setSubleagues((current) =>
      current.map((subleague) => (subleague.id === subleagueId ? { ...subleague, name: value } : subleague)),
    )
  }

  function removeSubleague(subleagueId) {
    setSubleagues((current) => (current.length > 1 ? current.filter((subleague) => subleague.id !== subleagueId) : current))
  }

  function addDivision(subleagueId) {
    setSubleagues((current) =>
      current.map((subleague) =>
        subleague.id === subleagueId
          ? {
              ...subleague,
              divisions: [...subleague.divisions, createDivision(`Division ${subleague.divisions.length + 1}`)],
            }
          : subleague,
      ),
    )
  }

  function updateDivisionName(subleagueId, divisionId, value) {
    setSubleagues((current) =>
      current.map((subleague) =>
        subleague.id === subleagueId
          ? {
              ...subleague,
              divisions: subleague.divisions.map((division) =>
                division.id === divisionId ? { ...division, name: value } : division,
              ),
            }
          : subleague,
      ),
    )
  }

  function removeDivision(subleagueId, divisionId) {
    setSubleagues((current) =>
      current.map((subleague) =>
        subleague.id === subleagueId && subleague.divisions.length > 1
          ? { ...subleague, divisions: subleague.divisions.filter((division) => division.id !== divisionId) }
          : subleague,
      ),
    )
  }

  function addTeam() {
    setTeams((current) => [...current, createTeam(getDefaultPlacement(structure))])
  }

  function updateTeam(teamId, field, value) {
    setTeams((current) =>
      current.map((team) => {
        if (team.id !== teamId) {
          return team
        }

        if (field === 'subleague') {
          const nextSubleague = placementOptions.find((option) => option.subleague === value)
          return {
            ...team,
            subleague: value,
            division: nextSubleague?.divisions[0] || '',
          }
        }

        return { ...team, [field]: value }
      }),
    )
  }

  function removeTeam(teamId) {
    setTeams((current) => (current.length > 1 ? current.filter((team) => team.id !== teamId) : current))
  }

  function placeTeam(teamId, subleague, division) {
    setTeams((current) =>
      current.map((team) => (team.id === teamId ? { ...team, subleague, division } : team)),
    )
  }

  function duplicateTeam(teamId) {
    setTeams((current) => {
      const index = current.findIndex((team) => team.id === teamId)
      if (index < 0) return current
      const source = current[index]
      const copy = {
        ...createTeam({ subleague: source.subleague, division: source.division }),
        name: source.name,
        nick_name: source.nick_name,
        city: source.city,
        country: source.country,
        abbreviation: '',
      }
      const next = current.slice()
      next.splice(index + 1, 0, copy)
      return next
    })
  }

  function fillClubs(count) {
    const requested = Number.parseInt(String(count), 10)
    if (!Number.isFinite(requested) || requested < 1) return

    const placements = []
    for (const option of placementOptions) {
      const divisions = option.divisions?.length ? option.divisions : ['']
      for (const division of divisions) {
        placements.push({ subleague: option.subleague || '', division })
      }
    }
    if (!placements.length) {
      placements.push(getDefaultPlacement(structure))
    }

    setTeams((current) => {
      const kept = current.filter(hasStartedTeam)
      const used = new Set(kept.map((team) => cleanText(team.abbreviation)?.toUpperCase()).filter(Boolean))
      let serial = 0
      for (const team of current) {
        const match = /^Club (\d+)$/.exec(team.name || '')
        if (match) serial = Math.max(serial, Number(match[1]))
      }

      const rows = []
      for (let index = 0; index < requested; index += 1) {
        serial += 1
        let abbreviation = `C${String(serial).padStart(2, '0')}`.slice(0, 12)
        while (used.has(abbreviation.toUpperCase())) {
          serial += 1
          abbreviation = `C${String(serial).padStart(2, '0')}`.slice(0, 12)
        }
        used.add(abbreviation.toUpperCase())
        const placement = placements[index % placements.length]
        rows.push({
          ...createTeam(placement),
          name: `Club ${serial}`,
          nick_name: `Nick ${serial}`,
          abbreviation,
          country: regionCountry,
          city: '',
        })
      }

      return kept.length ? [...kept, ...rows] : rows
    })
  }

  async function handleCreateLeague(event) {
    event.preventDefault()
    const validationError = validateLeagueForm({
      basic,
      schedule,
      subleagues,
      teams: teamsForPayload,
      playoffs,
    })
    if (validationError) {
      if (validationError === 'Each started team row needs a name, nickname, abbreviation, and country.') {
        setNotice(null)
        globalThis.document?.getElementById('league-teams')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
        return
      }
      setNotice({
        tone: 'error',
        title: 'League payload needs attention',
        message: validationError,
      })
      return
    }

    setNotice(null)

    try {
      const created = await createLeagueAction.execute(payloadPreview)
      clearAuthoringDraft(DRAFT_STORAGE_KEY)
      if (created?.id) {
        navigate(`/leagues/${created.id}`, { state: { authoringNext: 'league' } })
        return
      }
      setNotice({
        tone: 'error',
        title: 'League creation failed',
        message: 'The server did not return a league id.',
      })
    } catch {
      // surfaced via createLeagueAction.error
    }
  }

  async function handleImportLeague() {
    if (!cleanText(csvText)) {
      setNotice({
        tone: 'error',
        title: 'CSV import is empty',
        message: 'Paste the league CSV text before running the import.',
      })
      return
    }

    setNotice(null)

    try {
      const created = await importLeagueAction.execute({ csv_text: csvText })
      clearAuthoringDraft(DRAFT_STORAGE_KEY)
      if (created?.id) {
        navigate(`/leagues/${created.id}`, { state: { authoringNext: 'league' } })
        return
      }
      setNotice({
        tone: 'error',
        title: 'League import failed',
        message: 'The server did not return a league id.',
      })
    } catch {
      // surfaced via importLeagueAction.error
    }
  }

  async function toggleCopyClubs(checked) {
    setCopyClubs(checked)
    if (!cloneFrom) return
    if (!checked) {
      if (placeholderTeamsRef.current) setTeams(placeholderTeamsRef.current)
      return
    }
    if (copiedTeamsRef.current) {
      setTeams(copiedTeamsRef.current)
      return
    }
    try {
      const payload = await getJson(`/api/leagues/${cloneFrom}/clone-template?copy_clubs=1`)
      const copied = teamsFromCloneTemplate(payload.teams || [])
      copiedTeamsRef.current = copied
      setTeams(copied)
    } catch (error) {
      setCopyClubs(false)
      setNotice({
        tone: 'error',
        title: 'Could not copy clubs',
        message: error?.message || 'The clone template did not return club identity.',
      })
    }
  }

  if (cloneFrom && cloneTemplate.error) {
    return (
      <ErrorState
        error={cloneTemplate.error}
        onRetry={cloneTemplate.reload}
      />
    )
  }

  if (cloneFrom && (!cloneReady || cloneTemplate.loading)) {
    return <LoadingState label="Loading league clone..." />
  }

  return (
    <AuthoringErrorBoundary>
      <AuthoringDensity>
      <div className="space-y-4">
        <PageHeader
        eyebrow="Edit League"
        title="Create"
        subtitle="Write League. Build league identity, division structure, schedule, optional playoffs, and team roster. Relegation rules are supported via CSV import only."
          meta={[
            { label: 'Sections', value: String(CREATE_LEAGUE_SECTIONS.length), tone: 'accent' },
            { label: 'Subleagues', value: String(subleagues.length) },
            { label: 'Team Rows', value: String(activeTeamCount), tone: activeTeamCount ? 'success' : 'default' },
          ]}
          actions={
            <>
              <HelpPanel
                title="Quick start — what you must fill in"
                summary="Name, abbreviation, region, structure, schedule mode, and at least one complete team row are required."
              >
                <HelpText>
                  Work top to bottom: define subleagues/divisions first, then schedule counts, optional playoffs, then assign teams.
                  Use <span className="font-semibold text-ink">Create league</span> for the form or <span className="font-semibold text-ink">Import CSV</span> for bulk
                  data (including relegation rules).
                </HelpText>
                <HelpList
                  items={[
                    'Required: league name, abbreviation, region (world map or country), schedule numbers for your chosen mode, and ≥1 team with name + nickname + abbreviation + country.',
                    'Structure names: optional when you have only one subleague and/or only one division (blank uses the league abbreviation). Required once you add a second of either.',
                    'Optional: logo/colors, playoffs (who advances + series length), team branding, promo/rel rules (form section or CSV §4).',
                    'League type is fixed as a major Club league for now. Prestige is omitted here — it will track club prestige later.',
                    '1. Basic Info — identity, region or country, and the rule pack.',
                    '2. Structure — define subleagues and divisions before touching teams.',
                    '3. Schedule — pick total games or opponent-class counts; only fill fields for the active mode.',
                    '4. Playoffs — optional: who advances + series length; creates a postseason tournament on save.',
                    '5. Teams — add clubs with complete name/nickname/abbreviation/country and assign divisions.',
                    '6. Relegation — Promo / Rel on the form, or CSV section 4 on import.',
                  ]}
                />
                <HelpCallout tone="accent" title="Promotion / relegation">
                  Use the Promo / Rel section to link an existing target league (automatic top/bottom moves, optional
                  wildcard, or a playoff tournament you create/attach). CSV section 4 still works for bulk import.
                </HelpCallout>
              </HelpPanel>
              <Link
                to="/leagues"
                className="inline-flex border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
              >
                View leagues
              </Link>
              <ActionButton
                type="submit"
                form="create-league-form"
                tone="accent"
                disabled={createLeagueAction.loading || importLeagueAction.loading}
              >
                {createLeagueAction.loading ? 'Creating...' : 'Create league'}
              </ActionButton>
            </>
          }
        />

        <SectionNavigator sections={CREATE_LEAGUE_SECTIONS} />

        {cloneFrom && cloneReady ? (
          <StatusBanner
            tone="info"
            title="Cloned draft"
            message={`${cloneTemplate.data?.name || 'This league'} is loaded as a new league. Change the name before you save — league names have to be unique. Club rows start blank unless you copy club identity. Save creates a new league and leaves the source in place.`}
          />
        ) : null}

        {draftRestored ? (
          <StatusBanner
            tone="info"
            title="Draft restored"
            message="Your last league draft was loaded from this browser. Changes autosave locally every few seconds."
          />
        ) : null}

        {notice ? (
          <StatusBanner tone={notice.tone} title={notice.title} message={notice.message} />
        ) : null}

        {createLeagueAction.error && !notice ? (
          <StatusBanner
            tone="error"
            title="League creation failed"
            message={createLeagueAction.error.message || 'The server rejected the league payload.'}
          />
        ) : null}

        {importLeagueAction.error && !notice ? (
          <StatusBanner
            tone="error"
            title="League import failed"
            message={importLeagueAction.error.message || 'The server rejected the pasted CSV payload.'}
          />
        ) : null}

        <AuthoringPageGrid>
          <form id="create-league-form" onSubmit={handleCreateLeague} className="min-w-0 space-y-6">
            <Panel title="Editor" subtitle="Keep an eye on the shape of the outbound payload as you edit each section.">
              <StatPillGrid>
                <StatPill label="Subleagues" value={String(subleagues.length)} />
                <StatPill label="Divisions" value={String(divisionTotal)} />
                <StatPill label="Active Teams" value={String(activeTeamCount)} tone={activeTeamCount ? 'success' : 'default'} />
                <StatPill
                  label="Playoffs"
                  value={playoffs.enabled ? String(playoffFieldSize || '—') : 'Off'}
                  tone={playoffs.enabled ? 'accent' : 'default'}
                />
              </StatPillGrid>
            </Panel>

            <BasicInfoSection
              basic={basic}
              onUpdate={updateBasic}
              mapRegionOptions={mapRegionOptions}
              customRegionOptions={customRegionOptions}
              countryOptions={countryOptions}
            />

            <StructureSection
              subleagues={subleagues}
              leagueAbbreviation={basic.abbreviation}
              onAddSubleague={addSubleague}
              onUpdateSubleagueName={updateSubleagueName}
              onRemoveSubleague={removeSubleague}
              onAddDivision={addDivision}
              onUpdateDivisionName={updateDivisionName}
              onRemoveDivision={removeDivision}
            />

            <ScheduleSection
              schedule={schedule}
              onUpdate={updateSchedule}
              highlightMissingOpponentCounts={
                notice?.tone === 'error' &&
                notice?.message?.includes('Fill in the division, same-subleague, and other-subleague')
              }
            />

            <PlayoffsSection
              playoffs={playoffs}
              divisionTotal={divisionTotal}
              subleagueTotal={subleagueTotal}
              playoffFieldSize={playoffFieldSize}
              onUpdate={updatePlayoffs}
              onEnable={enablePlayoffs}
            />

            <div id="league-relegation">
              <Panel
                title="Promotion / Relegation"
                subtitle="Link this league to another tier. Target league must already exist."
              >
                <RelegationRulesEditor
                  rules={relegationRules}
                  onChange={setRelegationRules}
                  leagues={leaguesQuery.data || []}
                  tournaments={tournamentsQuery.data || []}
                  structure={structure}
                  allowCreateTournament
                />
              </Panel>
            </div>

            {cloneFrom ? (
              <ToggleField
                label="Copy club identity"
                hint="Off starts blank rows; on copies names and branding."
                tip="Off: one blank club row per source team, with division already filled. On: also copy name, nickname, abbreviation, city, and country. Rosters and results always stay on the source league."
                checked={copyClubs}
                onChange={(checked) => toggleCopyClubs(checked)}
              />
            ) : null}

            <TeamsSection
              presentation="spreadsheet"
              teams={teams}
              placementOptions={placementOptions}
              onAddTeam={addTeam}
              onUpdateTeam={updateTeam}
              onRemoveTeam={removeTeam}
              onDuplicateTeam={duplicateTeam}
              onPlaceTeam={placeTeam}
              onFillClubs={fillClubs}
              divisionCount={divisionTotal}
              defaultCountry={regionCountry}
              showCountryColumn={!regionCountry}
            />

            <JsonPreview
              title="League Payload Preview"
              subtitle="This is the JSON body sent to `POST /api/leagues` when you click Create League."
              payload={payloadPreview}
            />

            <div id="league-import">
              <Panel
                title="CSV Import"
                subtitle="Optional bulk import — supports all form fields plus relegation rules in section 4."
                followExpandAll={false}
                defaultExpanded={false}
                action={
                  <ActionButton
                    type="button"
                    tone="accent"
                    onClick={handleImportLeague}
                    disabled={importLeagueAction.loading || createLeagueAction.loading}
                  >
                    {importLeagueAction.loading ? 'Importing...' : 'Import CSV'}
                  </ActionButton>
                }
              >
                <HelpPanel title="CSV section layout" summary="Four blocks separated by blank lines: league header, structure, teams, relegation.">
                  <HelpList
                    items={[
                      'Section 1 — one row: league_name, abbreviation, region, type, uses_dh, schedule_type, total_games, games_vs_div, games_vs_subleague, games_vs_other. An old level column is still accepted.',
                      'Section 2 — one row per division: subleague_name, division_name',
                      'Section 3 — one row per team: team_name, nick_name, abbreviation, subleague, division, country, logo_file, color1, color2',
                      'Section 4 — optional relegation: relegation_from_division (Subleague|Division), relegation_to_league, relegation_to_division, spots, rule_type',
                    ]}
                  />
                  <HelpCallout title="Region + type in CSV">
                    Use a catalog region or country name (e.g. Europe, Japan). Type may be Club or major (both store as Club). Playoffs are not
                    created from CSV yet — use the form Playoffs section or Create Tournament afterward.
                  </HelpCallout>
                  <HelpCallout title="Relegation via CSV">
                    Target league must already exist when importing cross-league relegation (`relegation_to_league` matches league name). Use `bottom_n` to drop teams, `top_n` to promote them. `playoff` can attach/create a tournament; `wildcard` colors standings (and expands a playoff field when enabled on a rule).
                  </HelpCallout>
                  <ExampleBlock title="Relegation row examples">
                    {`relegation_from_division,relegation_to_league,relegation_to_division,spots,rule_type
Main|East,European Super League 2,Main,2,bottom_n
Main|East,European Super League,Main,2,top_n`}
                  </ExampleBlock>
                  <HelpCallout tone="warning" title="Import replaces the form">
                    CSV import ignores fields above. Paste the full payload each time.
                  </HelpCallout>
                </HelpPanel>

                <div className="mt-4">
                  <Field label="CSV Text" hint="Blank lines split league info, structure, teams, and relegation sections.">
                    <TextAreaInput
                      rows={14}
                      value={csvText}
                      onChange={(event) => setCsvText(event.target.value)}
                      placeholder={`league_name,abbreviation,region,type,uses_dh,schedule_type,total_games,games_vs_div,games_vs_subleague,games_vs_other
Global Diamond League,GDL,Europe,Club,true,total_games,162,,,

subleague_name,division_name
Main,East
Main,West

team_name,nick_name,abbreviation,subleague,division,country,logo_file,color1,color2

relegation_from_division,relegation_to_league,relegation_to_division,spots,rule_type
Main|East,European Super League 2,Main,2,bottom_n`}
                    />
                  </Field>
                </div>
              </Panel>
            </div>

            <div className="flex flex-wrap items-center justify-end gap-3 border-t border-rule pt-4">
              <ActionButton
                type="submit"
                tone="accent"
                disabled={createLeagueAction.loading || importLeagueAction.loading}
              >
                {createLeagueAction.loading ? 'Creating...' : 'Create league'}
              </ActionButton>
            </div>
          </form>

          <AuthoringGuideRail
            title="Guide"
            subtitle="Section jumps and readiness while you shape the league."
            sections={CREATE_LEAGUE_SECTIONS}
            checks={readinessChecks}
          >
            <HelpText>
              Payload JSON lives at the bottom near teams and CSV import. Use this rail to jump sections without leaving the form.
            </HelpText>
          </AuthoringGuideRail>
        </AuthoringPageGrid>
      </div>
      </AuthoringDensity>
    </AuthoringErrorBoundary>
  )
}

export default CreateLeague
