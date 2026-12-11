/*
 * FILE GUIDE — FranchiseMap.jsx
 * What this is: Commissioner wizard for expansion, relocation, and realignment (SIM-241).
 * What the user sees: Three-mode form to grow leagues, move cities, or reshuffle divisions.
 * API endpoints: POST /api/commissioner/franchise-events, GET leagues/teams/divisions/season.
 */
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import {
  ActionButton,
  Field,
  SelectInput,
  StatusBanner,
  TextInput,
  ToggleField,
} from '../components/AuthoringKit.jsx'
import { HomeVenueFields, citiesFromTeam } from '../components/HomeVenueFields.jsx'
import DataTable from '../components/DataTable.jsx'
import { franchiseEventTableColumns } from '../components/FranchiseEventsTable.jsx'
import { clearJsonCache, postJson, useApiAction, useJson } from '../lib/api.js'
import { teamName } from '../lib/format.js'

const MODES = [
  { id: 'expansion', label: 'Expand' },
  { id: 'relocation', label: 'Relocate' },
  { id: 'realignment', label: 'Realign' },
]

function blankExpansion() {
  return {
    league_id: '',
    division_id: '',
    name: '',
    nick_name: '',
    abbreviation: '',
    country: '',
    cities: [],
    ballpark_ids: [],
    home_venue_policy: 'own',
    generate_roster: true,
    acknowledge_mid_season: false,
  }
}

function blankRelocation() {
  return {
    team_id: '',
    name: '',
    nick_name: '',
    abbreviation: '',
    country: '',
    cities: [],
    ballpark_ids: [],
    home_venue_policy: 'own',
    acknowledge_mid_season: false,
  }
}

/**
 * Commissioner franchise map page.
 */
function FranchiseMap() {
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedMode = searchParams.get('mode')
  const mode = MODES.some((item) => item.id === requestedMode) ? requestedMode : 'expansion'
  const seasonQuery = useJson('/api/season/state')
  const leaguesQuery = useJson('/api/leagues')
  const teamsQuery = useJson('/api/teams/picker')
  const eventsQuery = useJson('/api/commissioner/franchise-events?limit=40')

  useEffect(() => {
    if (MODES.some((item) => item.id === requestedMode)) {
      return
    }
    const next = new URLSearchParams(searchParams)
    next.set('mode', 'expansion')
    setSearchParams(next, { replace: true })
  }, [requestedMode, searchParams, setSearchParams])

  function setMode(nextMode) {
    const next = new URLSearchParams(searchParams)
    next.set('mode', nextMode)
    setSearchParams(next, { replace: true })
  }

  const [expandForm, setExpandForm] = useState(blankExpansion)
  const [relocateForm, setRelocateForm] = useState(blankRelocation)
  const [realignTeamId, setRealignTeamId] = useState('')
  const [realignDivisionId, setRealignDivisionId] = useState('')
  const [acknowledgeMidSeason, setAcknowledgeMidSeason] = useState(false)
  const [resultBanner, setResultBanner] = useState(null)

  const isOffseason = Boolean(
    seasonQuery.data?.is_offseason ?? seasonQuery.data?.current_phase === 'offseason',
  )

  const divisionsQuery = useJson(
    expandForm.league_id ? `/api/leagues/${expandForm.league_id}/divisions` : null,
    { deps: [expandForm.league_id] },
  )

  const clubTeams = useMemo(
    () => (teamsQuery.data || []).filter((team) => !team.is_national && team.league_id),
    [teamsQuery.data],
  )

  const selectedRelocateTeam = useMemo(
    () => clubTeams.find((team) => String(team.id) === String(relocateForm.team_id)),
    [clubTeams, relocateForm.team_id],
  )

  const realignTeam = useMemo(
    () => clubTeams.find((team) => String(team.id) === String(realignTeamId)),
    [clubTeams, realignTeamId],
  )

  const realignDivisionsQuery = useJson(
    realignTeam?.league_id ? `/api/leagues/${realignTeam.league_id}/divisions` : null,
    { deps: [realignTeam?.league_id] },
  )

  const action = useApiAction(async (body) => {
    const response = await postJson('/api/commissioner/franchise-events', body)
    clearJsonCache('/api/')
    eventsQuery.reload()
    teamsQuery.reload()
    return response
  })

  function selectRelocateTeam(teamId) {
    const team = clubTeams.find((row) => String(row.id) === String(teamId))
    setRelocateForm({
      team_id: teamId,
      name: team?.name || '',
      nick_name: team?.nick_name || '',
      abbreviation: team?.abbreviation || '',
      country: team?.country || '',
      cities: citiesFromTeam(team),
      ballpark_ids: Array.isArray(team?.ballpark_ids) ? team.ballpark_ids : [],
      home_venue_policy: team?.home_venue_policy || 'own',
      acknowledge_mid_season: relocateForm.acknowledge_mid_season,
    })
  }

  async function submitExpansion() {
    setResultBanner(null)
    try {
      const result = await action.execute({
        event_type: 'expansion',
        league_id: Number(expandForm.league_id),
        division_id: Number(expandForm.division_id),
        name: expandForm.name.trim(),
        nick_name: expandForm.nick_name.trim(),
        abbreviation: expandForm.abbreviation.trim(),
        country: expandForm.country.trim(),
        home_venue_policy: expandForm.home_venue_policy,
        cities: expandForm.home_venue_policy === 'own' ? expandForm.cities : [],
        ballpark_ids: expandForm.home_venue_policy === 'own' ? expandForm.ballpark_ids || [] : [],
        generate_roster: expandForm.generate_roster,
        acknowledge_mid_season: expandForm.acknowledge_mid_season || acknowledgeMidSeason,
      })
      setResultBanner({
        tone: 'success',
        message: `Expanded franchise #${result.franchise_id}. ${result.roster_added?.length || 0} roster players added.${
          result.warning ? ` ${result.warning}` : ''
        }`,
      })
      setExpandForm(blankExpansion())
    } catch (error) {
      setResultBanner({ tone: 'error', message: error.message || String(error) })
    }
  }

  async function submitRelocation() {
    setResultBanner(null)
    try {
      const result = await action.execute({
        event_type: 'relocation',
        team_id: Number(relocateForm.team_id),
        name: relocateForm.name.trim(),
        nick_name: relocateForm.nick_name.trim(),
        abbreviation: relocateForm.abbreviation.trim(),
        country: relocateForm.country.trim(),
        home_venue_policy: relocateForm.home_venue_policy,
        cities: relocateForm.home_venue_policy === 'own' ? relocateForm.cities : [],
        ballpark_ids: relocateForm.home_venue_policy === 'own' ? relocateForm.ballpark_ids || [] : [],
        acknowledge_mid_season: relocateForm.acknowledge_mid_season || acknowledgeMidSeason,
      })
      setResultBanner({
        tone: 'success',
        message: `Relocated franchise #${result.franchise_id}. ${result.history_rows_preserved} prior season history rows preserved.${
          result.warning ? ` ${result.warning}` : ''
        }`,
      })
    } catch (error) {
      setResultBanner({ tone: 'error', message: error.message || String(error) })
    }
  }

  async function submitRealignment() {
    setResultBanner(null)
    try {
      const result = await action.execute({
        event_type: 'realignment',
        team_id: Number(realignTeamId),
        division_id: Number(realignDivisionId),
        acknowledge_mid_season: acknowledgeMidSeason,
      })
      setResultBanner({
        tone: 'success',
        message: `Realigned ${result.moves?.length || 0} club(s). Past standings keep archived division ids.${
          result.warning ? ` ${result.warning}` : ''
        }`,
      })
    } catch (error) {
      setResultBanner({ tone: 'error', message: error.message || String(error) })
    }
  }

  if ((leaguesQuery.loading || teamsQuery.loading || seasonQuery.loading) && !leaguesQuery.data) {
    return <LoadingState label="Loading franchise map tools..." />
  }
  if (leaguesQuery.error || teamsQuery.error) {
    return (
      <ErrorState
        error={leaguesQuery.error || teamsQuery.error}
        onRetry={() => [leaguesQuery, teamsQuery, seasonQuery].forEach((q) => q.reload())}
      />
    )
  }

  const divisions = divisionsQuery.data?.divisions || []
  const realignDivisions = realignDivisionsQuery.data?.divisions || []

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Edit League"
        title={MODES.find((item) => item.id === mode)?.label || 'Expand'}
        subtitle="Write this change on its own wizard. Franchise id stays stable and history stays attached."
        meta={[
          { label: 'Event', value: seasonQuery.data?.active_event_name || '—', tone: isOffseason ? 'accent' : 'warning' },
          { label: 'Season', value: String(seasonQuery.data?.season || '—') },
        ]}
      />

      {!isOffseason ? (
        <StatusBanner
          tone="warning"
          title="Outside offseason"
          message="Map changes are safest in offseason. Check “Acknowledge mid-season” to force with a warning."
        />
      ) : null}

      {resultBanner ? (
        <StatusBanner
          tone={resultBanner.tone === 'error' ? 'error' : 'success'}
          title={resultBanner.tone === 'error' ? 'Could not apply' : 'Applied'}
          message={resultBanner.message}
        />
      ) : null}

      <div className="flex flex-wrap gap-2">
        {MODES.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => setMode(item.id)}
            className={[
              'border px-4 py-2 text-sm font-semibold uppercase tracking-[0.16em] transition',
              mode === item.id
                ? 'border-accent bg-paper-deep text-ink'
                : 'border-rule bg-paper-raised text-ink-muted hover:border-rule-strong',
            ].join(' ')}
          >
            {item.label}
          </button>
        ))}
      </div>

      {!isOffseason ? (
        <ToggleField
          label="Acknowledge mid-season"
          hint="Required outside offseason. Schedules may need a later rebuild."
          checked={acknowledgeMidSeason}
          onChange={setAcknowledgeMidSeason}
        />
      ) : null}

      {mode === 'expansion' ? (
        <Panel title="Expansion" subtitle="Add a club with a generated roster into an existing division.">
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="League">
              <SelectInput
                value={expandForm.league_id}
                onChange={(event) =>
                  setExpandForm((current) => ({
                    ...current,
                    league_id: event.target.value,
                    division_id: '',
                  }))
                }
              >
                <option value="">Select league</option>
                {(leaguesQuery.data || []).map((league) => (
                  <option key={league.id} value={league.id}>
                    {league.name}
                  </option>
                ))}
              </SelectInput>
            </Field>
            <Field label="Division">
              <SelectInput
                value={expandForm.division_id}
                onChange={(event) =>
                  setExpandForm((current) => ({ ...current, division_id: event.target.value }))
                }
                disabled={!expandForm.league_id}
              >
                <option value="">Select division</option>
                {divisions.map((division) => (
                  <option key={division.id} value={division.id}>
                    {division.subleague_name ? `${division.subleague_name} / ` : ''}
                    {division.name}
                  </option>
                ))}
              </SelectInput>
            </Field>
            <Field label="City / club name">
              <TextInput
                value={expandForm.name}
                onChange={(event) => setExpandForm((current) => ({ ...current, name: event.target.value }))}
              />
            </Field>
            <Field label="Nickname">
              <TextInput
                value={expandForm.nick_name}
                onChange={(event) =>
                  setExpandForm((current) => ({ ...current, nick_name: event.target.value }))
                }
              />
            </Field>
            <Field label="Abbreviation">
              <TextInput
                value={expandForm.abbreviation}
                onChange={(event) =>
                  setExpandForm((current) => ({ ...current, abbreviation: event.target.value }))
                }
              />
            </Field>
            <HomeVenueFields
              country={expandForm.country}
              cities={expandForm.cities}
              policy={expandForm.home_venue_policy}
              ballparkIds={expandForm.ballpark_ids}
              onCountryChange={(value) => setExpandForm((current) => ({ ...current, country: value }))}
              onCitiesChange={(cities) => setExpandForm((current) => ({ ...current, cities }))}
              onPolicyChange={(home_venue_policy) =>
                setExpandForm((current) => ({ ...current, home_venue_policy }))
              }
              onBallparkIdsChange={(ballpark_ids) =>
                setExpandForm((current) => ({ ...current, ballpark_ids }))
              }
            />
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-4">
            <ToggleField
              label="Generate roster"
              checked={expandForm.generate_roster}
              onChange={(value) => setExpandForm((current) => ({ ...current, generate_roster: value }))}
            />
            <ActionButton onClick={submitExpansion} disabled={action.loading}>
              {action.loading ? 'Expanding…' : 'Expand league'}
            </ActionButton>
          </div>
        </Panel>
      ) : null}

      {mode === 'relocation' ? (
        <Panel title="Relocation" subtitle="Name, cities, or no home park — same franchise id and history.">
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Franchise">
              <SelectInput
                value={relocateForm.team_id}
                onChange={(event) => selectRelocateTeam(event.target.value)}
              >
                <option value="">Select club</option>
                {clubTeams.map((team) => (
                  <option key={team.id} value={team.id}>
                    {teamName(team)} ({team.abbreviation})
                  </option>
                ))}
              </SelectInput>
            </Field>
            {selectedRelocateTeam ? (
              <p className="self-end text-sm text-ink-muted">
                Franchise id <strong>{selectedRelocateTeam.id}</strong>
                {' · '}
                <Link className="text-accent hover:underline" to={`/teams/${selectedRelocateTeam.id}`}>
                  Open team history
                </Link>
              </p>
            ) : null}
            <Field label="Name">
              <TextInput
                value={relocateForm.name}
                onChange={(event) => setRelocateForm((current) => ({ ...current, name: event.target.value }))}
              />
            </Field>
            <Field label="Nickname">
              <TextInput
                value={relocateForm.nick_name}
                onChange={(event) =>
                  setRelocateForm((current) => ({ ...current, nick_name: event.target.value }))
                }
              />
            </Field>
            <Field label="Abbreviation">
              <TextInput
                value={relocateForm.abbreviation}
                onChange={(event) =>
                  setRelocateForm((current) => ({ ...current, abbreviation: event.target.value }))
                }
              />
            </Field>
            <HomeVenueFields
              country={relocateForm.country}
              cities={relocateForm.cities}
              policy={relocateForm.home_venue_policy}
              ballparkIds={relocateForm.ballpark_ids}
              onCountryChange={(value) => setRelocateForm((current) => ({ ...current, country: value }))}
              onCitiesChange={(cities) => setRelocateForm((current) => ({ ...current, cities }))}
              onPolicyChange={(home_venue_policy) =>
                setRelocateForm((current) => ({ ...current, home_venue_policy }))
              }
              onBallparkIdsChange={(ballpark_ids) =>
                setRelocateForm((current) => ({ ...current, ballpark_ids }))
              }
            />
          </div>
          <div className="mt-4">
            <ActionButton onClick={submitRelocation} disabled={action.loading || !relocateForm.team_id}>
              {action.loading ? 'Relocating…' : 'Relocate franchise'}
            </ActionButton>
          </div>
        </Panel>
      ) : null}

      {mode === 'realignment' ? (
        <Panel title="Realignment" subtitle="Move a club between divisions without wiping archived standings.">
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Club">
              <SelectInput
                value={realignTeamId}
                onChange={(event) => {
                  setRealignTeamId(event.target.value)
                  setRealignDivisionId('')
                }}
              >
                <option value="">Select club</option>
                {clubTeams.map((team) => (
                  <option key={team.id} value={team.id}>
                    {teamName(team)}
                  </option>
                ))}
              </SelectInput>
            </Field>
            <Field label="New division">
              <SelectInput
                value={realignDivisionId}
                onChange={(event) => setRealignDivisionId(event.target.value)}
                disabled={!realignTeam}
              >
                <option value="">Select division</option>
                {realignDivisions.map((division) => (
                  <option key={division.id} value={division.id}>
                    {division.subleague_name ? `${division.subleague_name} / ` : ''}
                    {division.name}
                  </option>
                ))}
              </SelectInput>
            </Field>
          </div>
          <div className="mt-4">
            <ActionButton
              onClick={submitRealignment}
              disabled={action.loading || !realignTeamId || !realignDivisionId}
            >
              {action.loading ? 'Realigning…' : 'Apply realignment'}
            </ActionButton>
          </div>
        </Panel>
      ) : null}

      <Panel title="Recent franchise events" subtitle="Audit trail for map changes — expansion, relocation, and realignment.">
        {(eventsQuery.data || []).length ? (
          <DataTable
            rows={eventsQuery.data}
            columns={franchiseEventTableColumns({ includeFranchise: true })}
          />
        ) : (
          <EmptyState title="No franchise events yet" description="Apply expansion, relocation, or realignment above." />
        )}
      </Panel>
    </div>
  )
}

export default FranchiseMap
