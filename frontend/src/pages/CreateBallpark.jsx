/*
 * FILE GUIDE — CreateBallpark.jsx
 * What this is: Commissioner form to create a new ballpark (blank or cloneFrom).
 * API endpoints: POST /api/parks, GET /api/parks/:id/edit, GET /api/teams/picker, GET /api/tournaments
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import BallparkAuthoringForm from '../components/BallparkAuthoringForm.jsx'
import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { ActionButton, StatusBanner } from '../components/AuthoringKit.jsx'
import { postJson, useApiAction, useJson } from '../lib/api.js'
import {
  ballparkFormFromClone,
  buildBallparkPayload,
  defaultBallparkForm,
  validateBallparkForm,
} from '../lib/ballparkAuthoring.js'

function CreateBallpark() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const cloneFrom = searchParams.get('cloneFrom')
  const [form, setForm] = useState(defaultBallparkForm)
  const [cloneReady, setCloneReady] = useState(!cloneFrom)
  const cloneApplied = useRef(false)
  const [validationError, setValidationError] = useState(null)
  const cloneSource = useJson(cloneFrom ? `/api/parks/${cloneFrom}/edit` : null, {
    enabled: Boolean(cloneFrom),
    deps: [cloneFrom],
  })
  const teamsQuery = useJson('/api/teams/picker')
  const tournamentsQuery = useJson('/api/tournaments')
  const createAction = useApiAction((payload) => postJson('/api/parks', payload))

  useEffect(() => {
    if (!cloneFrom || !cloneSource.data || cloneApplied.current) return
    cloneApplied.current = true
    setForm(ballparkFormFromClone(cloneSource.data))
    setCloneReady(true)
  }, [cloneFrom, cloneSource.data])

  const teamOptions = useMemo(
    () =>
      (teamsQuery.data || [])
        .filter((team) => team.league_id)
        .map((team) => ({
          value: team.id,
          label: `${team.name} ${team.nick_name || ''} (${team.abbreviation})`.trim(),
        })),
    [teamsQuery.data],
  )

  const tournamentOptions = useMemo(
    () =>
      (tournamentsQuery.data || []).map((tournament) => ({
        value: tournament.id,
        label: `${tournament.name}${tournament.season ? ` (${tournament.season})` : ''}`,
      })),
    [tournamentsQuery.data],
  )

  async function handleSubmit(event) {
    event.preventDefault()
    const error = validateBallparkForm(form)
    if (error) {
      setValidationError(error)
      return
    }
    setValidationError(null)
    const result = await createAction.run(buildBallparkPayload(form))
    if (result?.id) {
      navigate(`/parks/${result.id}`)
    }
  }

  if (cloneFrom && cloneSource.error) {
    return <ErrorState error={cloneSource.error} onRetry={cloneSource.reload} />
  }

  if (cloneFrom && (!cloneReady || cloneSource.loading)) {
    return <LoadingState label="Loading ballpark clone..." />
  }

  return (
    <form className="space-y-6" onSubmit={handleSubmit}>
      <PageHeader
        eyebrow="Ballpark"
        title={cloneFrom ? 'Clone ballpark' : 'Create ballpark'}
        subtitle="Author park factors or fence dimensions, then assign teams and tournaments."
        meta={[{ label: 'Mode', value: form.authoring_mode === 'dimensions' ? 'Dimensions first' : 'Factors first', tone: 'accent' }]}
      />

      {cloneFrom && cloneReady ? (
        <StatusBanner
          tone="info"
          title="Cloned draft"
          message={`${cloneSource.data?.name || 'This ballpark'} is loaded as a new park. Team and tournament tenants are left empty so the source park keeps its clubs.`}
        />
      ) : null}

      {validationError ? <StatusBanner tone="error">{validationError}</StatusBanner> : null}
      {createAction.error ? <StatusBanner tone="error">{createAction.error}</StatusBanner> : null}

      <Panel title="Ballpark details">
        <BallparkAuthoringForm
          form={form}
          setForm={setForm}
          teamOptions={teamOptions}
          tournamentOptions={tournamentOptions}
        />
      </Panel>

      <div className="flex flex-wrap items-center gap-3">
        <ActionButton type="submit" disabled={createAction.loading}>
          {createAction.loading ? 'Creating…' : 'Create ballpark'}
        </ActionButton>
        <Link to="/parks" className="text-sm text-cyan-200 hover:text-cyan-100">
          Cancel
        </Link>
      </div>
    </form>
  )
}

export default CreateBallpark
