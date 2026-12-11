/*
 * FILE GUIDE — CreateTeam.jsx
 * What this is: Short commissioner form to add one club without the league wizard.
 * What the user sees: Name, nickname, abbreviation, city, league, and division.
 * Country appears only when the league region is not a single country. Outside
 * offseason a lock sits above the fields and submit stays disabled.
 * A league page opens this with ?league_id=&lock_league=1 so the league stays
 * fixed. Clone opens with ?cloneFrom=:id and prefills from GET /api/teams/:id.
 * A successful save always opens the new club.
 * API endpoints: GET /api/season/state, /api/leagues, /api/leagues/:id/divisions,
 *   /api/regions, /api/regions/custom, /api/teams/:id; POST /api/teams
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { ActionButton, Field, SelectInput, StatusBanner, TextInput } from '../components/AuthoringKit.jsx'
import { TeamLocationFields } from '../components/TeamLocationFields.jsx'
import { clearJsonCache, postJson, useApiAction, useJson } from '../lib/api.js'
import {
  buildCreateTeamPayload,
  defaultCountryForLeagueRegion,
  formFromTeamClone,
  leaguePageAfterCreate,
  lockedLeagueIdFromSearch,
  validateCreateTeamForm,
} from '../lib/teamCreate.js'

const LOCK_TITLE = 'Division placement locked outside offseason'
const LOCK_MESSAGE =
  'Advance into offseason to change division or subleague placement. Branding and league affiliation can still be saved.'

function CreateTeam() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const cloneFrom = searchParams.get('cloneFrom')
  const lockedLeagueId = lockedLeagueIdFromSearch(searchParams)
  const [form, setForm] = useState({
    name: '',
    nick_name: '',
    abbreviation: '',
    city: '',
    country: '',
    league_id: lockedLeagueId || searchParams.get('league_id') || '',
    division_id: searchParams.get('division_id') || '',
  })
  const [cloneReady, setCloneReady] = useState(!cloneFrom)
  const cloneApplied = useRef(false)
  const [validationError, setValidationError] = useState(null)

  const seasonQuery = useJson('/api/season/state')
  const leaguesQuery = useJson('/api/leagues')
  const regionsQuery = useJson('/api/regions')
  const customRegionsQuery = useJson('/api/regions/custom')
  const cloneSource = useJson(cloneFrom ? `/api/teams/${cloneFrom}` : null, {
    enabled: Boolean(cloneFrom),
    deps: [cloneFrom],
  })
  const divisionsQuery = useJson(form.league_id ? `/api/leagues/${form.league_id}/divisions` : null, {
    deps: [form.league_id],
  })
  const createAction = useApiAction((payload) => postJson('/api/teams', payload))

  const seasonKnown = Boolean(seasonQuery.data)
  const isOffseason = Boolean(seasonQuery.data?.is_offseason ?? seasonQuery.data?.current_phase === 'offseason')
  const showLock = seasonKnown && !isOffseason

  const leagues = useMemo(
    () => [...(leaguesQuery.data || [])].sort((left, right) => (left.name || '').localeCompare(right.name || '')),
    [leaguesQuery.data],
  )
  const visibleLeagues = useMemo(
    () => (lockedLeagueId ? leagues.filter((league) => String(league.id) === lockedLeagueId) : leagues),
    [leagues, lockedLeagueId],
  )

  const selectedLeague = useMemo(
    () => leagues.find((league) => String(league.id) === String(form.league_id)) || null,
    [leagues, form.league_id],
  )

  const regionsReady = !regionsQuery.loading && !customRegionsQuery.loading
  const fixedCountry = useMemo(() => {
    if (!selectedLeague || !regionsReady) return undefined
    return defaultCountryForLeagueRegion(selectedLeague.region, {
      regions: regionsQuery.data || [],
      customRegions: customRegionsQuery.data || [],
    })
  }, [selectedLeague, regionsReady, regionsQuery.data, customRegionsQuery.data])

  const divisionOptions = useMemo(() => {
    const divisions = divisionsQuery.data?.divisions || []
    return divisions.map((division) => ({
      id: division.id,
      label: division.subleague_name ? `${division.subleague_name} — ${division.name}` : division.name,
    }))
  }, [divisionsQuery.data])

  useEffect(() => {
    if (!cloneFrom || !cloneSource.data || cloneApplied.current) return
    cloneApplied.current = true
    const cloned = formFromTeamClone(cloneSource.data)
    if (lockedLeagueId) {
      cloned.league_id = lockedLeagueId
    }
    setForm(cloned)
    setCloneReady(true)
  }, [cloneFrom, cloneSource.data, lockedLeagueId])

  if (lockedLeagueId && form.league_id !== lockedLeagueId) {
    setForm((current) => (
      current.league_id === lockedLeagueId ? current : { ...current, league_id: lockedLeagueId, division_id: '' }
    ))
  }

  if (form.league_id && !divisionsQuery.loading && divisionsQuery.data) {
    const validIds = new Set((divisionsQuery.data.divisions || []).map((division) => String(division.id)))
    if (form.division_id && !validIds.has(String(form.division_id))) {
      setForm((current) => ({ ...current, division_id: '' }))
    }
  }

  function updateField(key, value) {
    if (key === 'league_id' && lockedLeagueId) return
    setForm((current) => {
      const next = { ...current, [key]: value }
      if (key === 'league_id' && value !== current.league_id) {
        next.division_id = ''
      }
      return next
    })
  }

  async function handleSubmit(event) {
    event.preventDefault()
    if (!isOffseason) return
    const error = validateCreateTeamForm(form, { countryRequired: fixedCountry === null })
    if (error) {
      setValidationError(error)
      return
    }
    setValidationError(null)
    try {
      const result = await createAction.execute(buildCreateTeamPayload(form, fixedCountry))
      if (result?.team_id) {
        clearJsonCache('/api/leagues')
        navigate(`/teams/${result.team_id}`, { state: { authoringNext: 'team' } })
      }
    } catch {
      // useApiAction stores the error for the banner.
    }
  }

  if (cloneFrom && cloneSource.error) {
    return <ErrorState error={cloneSource.error} onRetry={cloneSource.reload} />
  }

  if (cloneFrom && (!cloneReady || cloneSource.loading)) {
    return <LoadingState label="Loading team clone..." />
  }

  const submitDisabled = !isOffseason || createAction.loading || (Boolean(form.league_id) && fixedCountry === undefined)
  const sourceLabel = cloneSource.data
    ? `${cloneSource.data.name || 'Club'}${cloneSource.data.nick_name ? ` ${cloneSource.data.nick_name}` : ''}`
    : 'This club'

  return (
    <form className="space-y-6" onSubmit={handleSubmit}>
      <PageHeader
        eyebrow="Teams"
        title={cloneFrom ? 'Clone team' : 'Add team'}
        subtitle="Name, nickname, abbreviation, city, and where the club plays. Colors, park, and owner stay on Edit Team."
      />

      {cloneFrom && cloneReady ? (
        <StatusBanner
          tone="info"
          title="Cloned draft"
          message={`${sourceLabel} is loaded as a new club. Adjust identity fields, then save.`}
        />
      ) : null}

      {showLock ? <StatusBanner tone="warning" title={LOCK_TITLE} message={LOCK_MESSAGE} /> : null}
      {validationError ? <StatusBanner tone="error" title="Check the form" message={validationError} /> : null}
      {createAction.error ? (
        <StatusBanner tone="error" title="Could not add team" message={createAction.error.message} />
      ) : null}

      <Panel title="Club" subtitle="Placement is limited to divisions in the selected league.">
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Name">
            <TextInput
              value={form.name}
              required
              onChange={(event) => updateField('name', event.target.value)}
            />
          </Field>
          <Field label="Nickname">
            <TextInput
              value={form.nick_name}
              required
              onChange={(event) => updateField('nick_name', event.target.value)}
            />
          </Field>
          <Field label="Abbreviation">
            <TextInput
              value={form.abbreviation}
              required
              maxLength={12}
              onChange={(event) => updateField('abbreviation', event.target.value)}
            />
          </Field>
          <Field
            label="League"
            hint={lockedLeagueId ? 'Locked to the league you opened this from.' : undefined}
          >
            <SelectInput
              value={form.league_id}
              required
              disabled={Boolean(lockedLeagueId)}
              onChange={(event) => updateField('league_id', event.target.value)}
            >
              {lockedLeagueId ? null : <option value="">Select league</option>}
              {visibleLeagues.map((league) => (
                <option key={league.id} value={league.id}>
                  {league.name}
                </option>
              ))}
              {lockedLeagueId && !visibleLeagues.length ? (
                <option value={lockedLeagueId}>{selectedLeague?.name || 'This league'}</option>
              ) : null}
            </SelectInput>
          </Field>
          <Field label="Division" hint="Choices are only this league's divisions.">
            <SelectInput
              value={form.division_id}
              required
              disabled={!form.league_id || divisionsQuery.loading}
              onChange={(event) => updateField('division_id', event.target.value)}
            >
              <option value="">{form.league_id ? 'Select division' : 'Select a league first'}</option>
              {divisionOptions.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </SelectInput>
          </Field>
          {form.league_id ? (
            <TeamLocationFields
              country={typeof fixedCountry === 'string' ? fixedCountry : form.country}
              city={form.city}
              onCountryChange={(value) => {
                if (typeof fixedCountry === 'string') return
                updateField('country', value)
              }}
              onCityChange={(value) => updateField('city', value)}
              showCountry={fixedCountry === null}
              countryHint="This league covers more than one country."
              cityHint={
                typeof fixedCountry === 'string'
                  ? `Cities in ${fixedCountry}`
                  : 'Searchable city catalog'
              }
            />
          ) : null}
        </div>
      </Panel>

      <div className="flex flex-wrap items-center gap-3">
        <ActionButton type="submit" tone="accent" disabled={submitDisabled}>
          {createAction.loading ? 'Adding…' : cloneFrom ? 'Clone team' : 'Add team'}
        </ActionButton>
        <Link to={leaguePageAfterCreate(lockedLeagueId) || '/teams'} className="text-sm text-link">
          Cancel
        </Link>
      </div>
    </form>
  )
}

export default CreateTeam
