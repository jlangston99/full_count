/*
 * FILE GUIDE — EditLeague.jsx
 * What this is: CreateLeague-style full authoring page for an existing league.
 * What the user sees: Sectioned editor (Basic + Promo/Rel always; Structure/Teams/Schedule/Playoffs editable in offseason).
 * API endpoints: GET /api/leagues/:id, /divisions, /relegation-rules, /api/season/state;
 *   PATCH /api/leagues/:id (metadata + promo/rel + offseason structure/placement/schedule/playoffs);
 *   GET /api/leagues/:id/delete-preview, DELETE /api/leagues/:id (offseason; keep franchises or dissolve);
 *   GET /api/regions, /api/leagues, /api/tournaments
 */
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import {
  ActionButton,
  AuthoringDensity,
  AuthoringErrorBoundary,
  AuthoringGuideRail,
  AuthoringPageGrid,
  HelpCallout,
  HelpList,
  HelpPanel,
  HelpText,
  JsonPreview,
  SectionNavigator,
  StatPill,
  StatPillGrid,
  StatusBanner,
} from '../components/AuthoringKit.jsx'
import { authoringChromeClass } from '../lib/authoringChrome.js'
import {
  BasicInfoSection,
  PlayoffsSection,
  ScheduleSection,
  StructureSection,
  TeamsSection,
} from '../components/league-authoring/index.js'
import { RelegationRulesEditor } from '../components/RelegationRulesEditor.jsx'
import { relegationRulesFromApi } from '../lib/relegationRulesDraft.js'
import AuthoringCreateCloneActions from '../components/AuthoringCreateCloneActions.jsx'
import DeleteLeagueButton from '../components/DeleteLeagueButton.jsx'
import { patchJson, useApiAction, useJson } from '../lib/api.js'
import { leagueLockedCreatePath } from '../lib/teamCreate.js'
import {
  EDIT_LEAGUE_SECTIONS,
  applyScheduleUpdate,
  basicFromLeague,
  buildLeagueEditPatch,
  cleanText,
  countDivisions,
  countSubleagues,
  createDivision,
  createSubleague,
  createTeam,
  defaultPlayoffMode,
  defaultPlayoffsState,
  getDefaultPlacement,
  hasStartedTeam,
  isCompleteTeam,
  normalizeStructure,
  playoffFieldSize as computePlayoffFieldSize,
  playoffsFromLeague,
  regionOptionsFromApi,
  scheduleFromLeague,
  subleaguesFromDivisionsApiWithIds,
  suggestedWildcardSpots,
  teamsFromLeague,
  validateBasicMetadata,
  validatePlayoffs,
  validateSchedule,
  validateStructureNames,
} from '../lib/leagueAuthoring.js'

function OffseasonLockNotice({ topic }) {
  return (
    <StatusBanner
      tone="warning"
      title={`${topic} locked outside offseason`}
      message={`${topic} can only be edited during the offseason. Mid-season regenerate is not allowed — advance into offseason to change these settings.`}
    />
  )
}

/**
 * CreateLeague-style Edit League page (SIM-26 shell + SIM-27 structure/placement + SIM-28 schedule).
 */
function EditLeague() {
  const { leagueId } = useParams()
  const leagueQuery = useJson(`/api/leagues/${leagueId}`, { deps: [leagueId] })
  const divisionsQuery = useJson(`/api/leagues/${leagueId}/divisions`, { deps: [leagueId] })
  const rulesQuery = useJson(`/api/leagues/${leagueId}/relegation-rules`, { deps: [leagueId] })
  const seasonQuery = useJson('/api/season/state')
  const regionsQuery = useJson('/api/regions')
  const leaguesQuery = useJson('/api/leagues')
  const tournamentsQuery = useJson('/api/tournaments')

  const { mapRegionOptions, customRegionOptions, countryOptions } = useMemo(
    () => regionOptionsFromApi(regionsQuery.data),
    [regionsQuery.data],
  )

  const [basic, setBasic] = useState(() => basicFromLeague(null))
  const [schedule, setSchedule] = useState(() => scheduleFromLeague(null))
  const [subleagues, setSubleagues] = useState(() => [createSubleague('')])
  const [playoffs, setPlayoffs] = useState(() => defaultPlayoffsState())
  const [teams, setTeams] = useState(() => [createTeam()])
  const [relegationRules, setRelegationRules] = useState([])
  const [notice, setNotice] = useState(null)
  const [hydratedKey, setHydratedKey] = useState('')

  const saveAction = useApiAction((payload) => patchJson(`/api/leagues/${leagueId}`, payload))

  const isOffseason = Boolean(seasonQuery.data?.is_offseason ?? seasonQuery.data?.current_phase === 'offseason')
  const structureEditable = isOffseason
  const scheduleEditable = isOffseason
  const playoffsEditable = isOffseason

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
  const editPreview = useMemo(
    () =>
      buildLeagueEditPatch({
        basic,
        relegationRules,
        leagues: leaguesQuery.data || [],
        structure,
        schedule,
        includeSchedule: scheduleEditable,
        subleagues,
        teams,
        includeStructure: structureEditable,
        playoffs,
        includePlayoffs: playoffsEditable,
      }),
    [
      basic,
      relegationRules,
      leaguesQuery.data,
      structure,
      schedule,
      scheduleEditable,
      subleagues,
      teams,
      structureEditable,
      playoffs,
      playoffsEditable,
    ],
  )

  if (leagueQuery.data && !divisionsQuery.loading) {
    const key = `${leagueId}:${leagueQuery.data.updated_at || leagueQuery.data.name}:${divisionsQuery.data ? 'div' : 'nodiv'}`
    if (key !== hydratedKey) {
      const nextSubleagues = subleaguesFromDivisionsApiWithIds(divisionsQuery.data)
      const normalized = normalizeStructure(nextSubleagues, leagueQuery.data.abbreviation)
      setBasic(basicFromLeague(leagueQuery.data))
      setSchedule(scheduleFromLeague(leagueQuery.data))
      setSubleagues(nextSubleagues)
      setTeams(teamsFromLeague(leagueQuery.data.teams, nextSubleagues.length ? nextSubleagues : normalized.map((sub, index) => ({
        ...sub,
        id: nextSubleagues[index]?.id || `subleague-${index}`,
        divisions: sub.divisions.map((division, divisionIndex) => ({
          ...division,
          id: nextSubleagues[index]?.divisions?.[divisionIndex]?.id || `division-${index}-${divisionIndex}`,
          persistedId: nextSubleagues[index]?.divisions?.[divisionIndex]?.persistedId,
        })),
        persistedId: nextSubleagues[index]?.persistedId,
      }))))
      setPlayoffs(playoffsFromLeague(leagueQuery.data))
      setHydratedKey(key)
    }
  }

  const [seenRulesSource, setSeenRulesSource] = useState(null)
  const [seenRulesLeagues, setSeenRulesLeagues] = useState(null)
  if (
    rulesQuery.data &&
    (rulesQuery.data !== seenRulesSource || leaguesQuery.data !== seenRulesLeagues)
  ) {
    setSeenRulesSource(rulesQuery.data)
    setSeenRulesLeagues(leaguesQuery.data)
    setRelegationRules(relegationRulesFromApi(rulesQuery.data, leaguesQuery.data || []))
  }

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
    setPlayoffs((current) => ({
      ...current,
      enabled,
      mode: defaultPlayoffMode(structure),
      wildcard_spots: String(suggestedWildcardSpots(divisionTotal)),
    }))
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
    setTeams((current) => {
      const target = current.find((team) => team.id === teamId)
      // Keep persisted clubs — only drop unsaved draft rows from the form.
      if (target?.persistedId != null) {
        return current
      }
      return current.length > 1 ? current.filter((team) => team.id !== teamId) : current
    })
  }

  async function handleSave(event) {
    event.preventDefault()
    const validationError = validateBasicMetadata(basic)
    if (validationError) {
      setNotice({ tone: 'error', title: 'League payload needs attention', message: validationError })
      return
    }
    if (structureEditable) {
      const structureError = validateStructureNames(subleagues)
      if (structureError) {
        setNotice({ tone: 'error', title: 'Structure needs attention', message: structureError })
        return
      }
      const started = teams.filter(hasStartedTeam)
      if (started.some((team) => !isCompleteTeam(team))) {
        setNotice({
          tone: 'error',
          title: 'Team rows need attention',
          message: 'Each started team row needs a name, nickname, abbreviation, and country.',
        })
        return
      }
    }
    if (scheduleEditable) {
      const scheduleError = validateSchedule(schedule)
      if (scheduleError) {
        setNotice({ tone: 'error', title: 'Schedule needs attention', message: scheduleError })
        return
      }
    }
    if (playoffsEditable) {
      const playoffError = validatePlayoffs(playoffs, structure)
      if (playoffError) {
        setNotice({ tone: 'error', title: 'Playoffs need attention', message: playoffError })
        return
      }
    }

    setNotice(null)
    try {
      await saveAction.execute(editPreview)
      const savedBits = ['Basic info', 'Promo/Rel']
      if (structureEditable) {
        savedBits.push('structure', 'team placement')
      }
      if (scheduleEditable) {
        savedBits.push('schedule')
      }
      if (playoffsEditable) {
        savedBits.push('playoffs')
      }
      setNotice({
        tone: 'success',
        title: 'League saved',
        message: `${savedBits.join(', ')} updated.${
          scheduleEditable
            ? ' Changing schedule regenerates upcoming regular-season games for this season.'
            : ''
        }${isOffseason ? '' : ' Structure, schedule, and playoffs unlock in offseason.'}`,
      })
      leagueQuery.reload()
      divisionsQuery.reload()
      rulesQuery.reload()
      seasonQuery.reload()
      setHydratedKey('')
    } catch {
      // surfaced via saveAction.error
    }
  }

  if ((leagueQuery.loading || divisionsQuery.loading) && !leagueQuery.data) {
    return <LoadingState label="Loading league editor..." />
  }

  if (leagueQuery.error) {
    return <ErrorState error={leagueQuery.error} onRetry={leagueQuery.reload} />
  }

  if (!leagueQuery.data) {
    return <EmptyState title="League missing" description="The requested league could not be found." />
  }

  return (
    <AuthoringErrorBoundary>
      <AuthoringDensity>
      <div className="space-y-4">
        <PageHeader
          eyebrow="Editing"
          title={`Edit League · ${leagueQuery.data.name}`}
          subtitle="CreateLeague-style sectioned editor. Basic + Promo/Rel always; structure, placement, and schedule save in offseason only."
          meta={[
            { label: 'Sections', value: String(EDIT_LEAGUE_SECTIONS.length), tone: 'accent' },
            { label: 'Event', value: seasonQuery.data?.active_event_name || '—' },
            {
              label: 'Structure',
              value: structureEditable ? 'Editable' : 'Locked',
              tone: structureEditable ? 'success' : 'default',
            },
            { label: 'Team Rows', value: String(activeTeamCount), tone: activeTeamCount ? 'success' : 'default' },
          ]}
          actions={
            <>
              <HelpPanel
                title="Edit League"
                summary="Same section layout as Create League. Structure and team placement save during offseason only."
              >
                <HelpText>
                  Basic + Promo/Rel always save. Structure, Teams placement, and Schedule use the shared Create League panels and
                  are editable only while the world clock is in offseason.
                </HelpText>
                <HelpList
                  items={[
                    'Offseason: add/rename/remove subleagues and divisions and reassign teams; changes persist.',
                    'Non-offseason: Structure and Teams stay locked — no mid-season regenerate.',
                    'Save writes Basic and Promo/Rel always, and structure, placement, and schedule during offseason.',
                    'Shared sections match Create League.',
                  ]}
                />
                <HelpCallout title="Promotion / relegation">
                  Promo/Rel uses the same rules editor as Create League.
                </HelpCallout>
              </HelpPanel>
              <AuthoringCreateCloneActions
                createTo="/create-league"
                cloneTo={`/create-league?cloneFrom=${leagueId}`}
              />
              <Link to={leagueLockedCreatePath(leagueId)} className={authoringChromeClass('create')}>
                Add team
              </Link>
              <DeleteLeagueButton leagueId={leagueId} />
              <Link to={`/leagues/${leagueId}`} className={authoringChromeClass('view')}>
                View league
              </Link>
              <ActionButton type="submit" form="edit-league-form" tone="save" disabled={saveAction.loading}>
                {saveAction.loading ? 'Saving...' : 'Save league'}
              </ActionButton>
            </>
          }
        />

        <SectionNavigator sections={EDIT_LEAGUE_SECTIONS} />

        {notice ? <StatusBanner tone={notice.tone} title={notice.title} message={notice.message} /> : null}
        {saveAction.error && !notice ? (
          <StatusBanner tone="error" title="Save failed" message={saveAction.error.message || 'The server rejected the league payload.'} />
        ) : null}

        <AuthoringPageGrid>
          <form id="edit-league-form" onSubmit={handleSave} className="min-w-0 space-y-6">
            <Panel title="Editor" subtitle="Live structure and roster counts for this league.">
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
              showPrestige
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
              disabled={!structureEditable}
              lockNotice={
                structureEditable ? (
                  <StatusBanner
                    tone="info"
                    title="Offseason structure edit"
                    message="Saving updates subleagues, divisions, and team placement. Create League structure behavior is unchanged."
                  />
                ) : (
                  <OffseasonLockNotice topic="Structure" />
                )
              }
            />

            <ScheduleSection
              schedule={schedule}
              onUpdate={updateSchedule}
              disabled={!scheduleEditable}
              highlightMissingOpponentCounts={
                notice?.tone === 'error' &&
                notice?.message?.includes('Fill in the division, same-subleague, and other-subleague')
              }
              lockNotice={
                scheduleEditable ? (
                  <StatusBanner
                    tone="info"
                    title="Offseason schedule edit"
                    message="Saving updates schedule config and regenerates upcoming regular-season games for this season. Create League schedule behavior is unchanged."
                  />
                ) : (
                  <OffseasonLockNotice topic="Schedule" />
                )
              }
            />

            <PlayoffsSection
              playoffs={playoffs}
              divisionTotal={divisionTotal}
              subleagueTotal={subleagueTotal}
              playoffFieldSize={playoffFieldSize}
              onUpdate={updatePlayoffs}
              onEnable={enablePlayoffs}
              disabled={!playoffsEditable}
              lockNotice={
                playoffsEditable ? (
                  <StatusBanner
                    tone="info"
                    title="Offseason playoffs edit"
                    message="Saving updates this league’s recurring playoff tournament config. Create League playoffs behavior is unchanged."
                  />
                ) : (
                  <OffseasonLockNotice topic="Playoffs" />
                )
              }
            />

            <div id="league-relegation">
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
                    leagues={leaguesQuery.data || []}
                    tournaments={tournamentsQuery.data || []}
                    structure={structure}
                    currentLeagueId={Number(leagueId)}
                    allowCreateTournament
                  />
                )}
              </Panel>
            </div>

            <TeamsSection
              teams={teams}
              placementOptions={placementOptions}
              onAddTeam={addTeam}
              onUpdateTeam={updateTeam}
              onRemoveTeam={removeTeam}
              disabled={!structureEditable}
              requireTeams={false}
              lockNotice={
                structureEditable ? (
                  <StatusBanner
                    tone="info"
                    title="Offseason team placement"
                    message="Reassign clubs to subleagues/divisions here. New complete rows are created on save; existing clubs are not deleted from this form."
                  />
                ) : (
                  <OffseasonLockNotice topic="Team placement" />
                )
              }
            />

            <JsonPreview
              title="Edit PATCH Preview"
              subtitle="JSON body sent to `PATCH /api/leagues/:id` (structure/placement/schedule included only in offseason)."
              payload={editPreview}
            />

            <div className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-800/80 pt-4">
              <ActionButton type="submit" tone="save" disabled={saveAction.loading}>
                {saveAction.loading ? 'Saving...' : 'Save league'}
              </ActionButton>
            </div>
          </form>

          <AuthoringGuideRail
            title="Guide"
            subtitle="Section jumps and readiness while you edit this league."
            sections={EDIT_LEAGUE_SECTIONS}
            checks={readinessChecks}
          >
            <HelpText>
              Payload JSON lives at the bottom of the form. Use this rail to jump sections while the Editor summary stays at the top.
            </HelpText>
          </AuthoringGuideRail>
        </AuthoringPageGrid>
      </div>
      </AuthoringDensity>
    </AuthoringErrorBoundary>
  )
}

export default EditLeague
