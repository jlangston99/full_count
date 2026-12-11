/*
 * FILE GUIDE — EditBallpark.jsx
 * What this is: Commissioner form to edit an existing ballpark.
 * API endpoints: GET /api/parks/:id/edit, PATCH /api/parks/:id
 */
import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import AuthoringCreateCloneActions from '../components/AuthoringCreateCloneActions.jsx'
import BallparkAuthoringForm from '../components/BallparkAuthoringForm.jsx'
import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { ActionButton, StatusBanner } from '../components/AuthoringKit.jsx'
import { patchJson, useApiAction, useJson } from '../lib/api.js'
import {
  ballparkFormFromApi,
  buildBallparkPayload,
  validateBallparkForm,
} from '../lib/ballparkAuthoring.js'

function EditBallpark() {
  const { parkId } = useParams()
  const park = useJson(`/api/parks/${parkId}/edit`, { deps: [parkId] })
  const teamsQuery = useJson('/api/teams/picker')
  const tournamentsQuery = useJson('/api/tournaments')
  const [form, setForm] = useState(null)
  const [validationError, setValidationError] = useState(null)
  const [savedNotice, setSavedNotice] = useState(null)
  const saveAction = useApiAction((payload) => patchJson(`/api/parks/${parkId}`, payload))

  useEffect(() => {
    if (park.data) {
      setForm(ballparkFormFromApi(park.data))
    }
  }, [park.data])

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

  if (park.loading && !form) {
    return <LoadingState label="Loading ballpark…" />
  }

  if (park.error) {
    return <ErrorState error={park.error} onRetry={() => park.reload()} />
  }

  if (!form) {
    return <EmptyState title="Park missing" description="The requested ballpark could not be loaded." />
  }

  async function handleSubmit(event) {
    event.preventDefault()
    const error = validateBallparkForm(form)
    if (error) {
      setValidationError(error)
      return
    }
    setValidationError(null)
    setSavedNotice(null)
    await saveAction.run(buildBallparkPayload(form))
    setSavedNotice('Ballpark saved.')
  }

  return (
    <form className="space-y-6" onSubmit={handleSubmit}>
      <PageHeader
        eyebrow="Ballpark"
        title={`Edit ${form.name || 'ballpark'}`}
        subtitle="Update factors, dimensions, and team/tournament assignments."
        meta={[
          { label: 'City', value: form.city, tone: 'accent' },
          { label: 'Country', value: form.country },
        ]}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <AuthoringCreateCloneActions
              createTo="/parks/create"
              cloneTo={`/parks/create?cloneFrom=${parkId}`}
            />
            <Link
              to={`/parks/${parkId}`}
              className="inline-flex rounded-xl border border-slate-700 bg-slate-900/80 px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-slate-100 transition hover:border-slate-600 hover:bg-slate-800"
            >
              View park
            </Link>
          </div>
        }
      />

      {validationError ? <StatusBanner tone="error">{validationError}</StatusBanner> : null}
      {saveAction.error ? <StatusBanner tone="error">{saveAction.error}</StatusBanner> : null}
      {savedNotice ? <StatusBanner tone="success">{savedNotice}</StatusBanner> : null}

      <Panel title="Ballpark details">
        <BallparkAuthoringForm
          form={form}
          setForm={setForm}
          teamOptions={teamOptions}
          tournamentOptions={tournamentOptions}
        />
      </Panel>

      <div className="flex flex-wrap items-center gap-3">
        <ActionButton type="submit" disabled={saveAction.loading}>
          {saveAction.loading ? 'Saving…' : 'Save ballpark'}
        </ActionButton>
        <Link to={`/parks/${parkId}`} className="text-sm text-cyan-200 hover:text-cyan-100">
          Back to park page
        </Link>
      </div>
    </form>
  )
}

export default EditBallpark
