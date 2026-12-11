/*
 * FILE GUIDE — CreatePlayer.jsx
 * What this is: Compact form to add a player (blank or cloneFrom).
 * API endpoints: POST /api/players, GET /api/teams/picker, GET /api/players/:id
 */
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { ActionButton, Field, SelectInput, StatusBanner, TextInput } from '../components/AuthoringKit.jsx'
import { postJson, useApiAction, useJson } from '../lib/api.js'
import {
  buildPlayerCreatePayload,
  formFromPlayerClone,
  validatePlayerCreateForm,
} from '../lib/playerCreate.js'
import { PLAYER_POSITIONS } from '../lib/playerDirectory.js'

function teamLabel(team) {
  const nickname = team.nick_name ? ` ${team.nick_name}` : ''
  const abbr = team.abbreviation ? ` (${team.abbreviation})` : ''
  return `${team.name || 'Team'}${nickname}${abbr}`.trim()
}

function CreatePlayer() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const cloneFrom = searchParams.get('cloneFrom')
  const teams = useJson('/api/teams/picker')
  const [form, setForm] = useState({ name: '', position: '', team_id: '', age: '' })
  const [cloneReady, setCloneReady] = useState(!cloneFrom)
  const cloneApplied = useRef(false)
  const [validationError, setValidationError] = useState(null)
  const cloneSource = useJson(cloneFrom ? `/api/players/${cloneFrom}` : null, {
    enabled: Boolean(cloneFrom),
    deps: [cloneFrom],
  })
  const createAction = useApiAction((payload) => postJson('/api/players', payload))

  useEffect(() => {
    if (!cloneFrom || !cloneSource.data || cloneApplied.current) return
    cloneApplied.current = true
    setForm(formFromPlayerClone(cloneSource.data))
    setCloneReady(true)
  }, [cloneFrom, cloneSource.data])

  async function handleSubmit(event) {
    event.preventDefault()
    const error = validatePlayerCreateForm(form)
    if (error) {
      setValidationError(error)
      return
    }
    setValidationError(null)
    try {
      const result = await createAction.execute(buildPlayerCreatePayload(form))
      if (result?.id) navigate(`/players/${result.id}`)
    } catch {
      // The status banner reads createAction.error.
    }
  }

  if (cloneFrom && cloneSource.error) {
    return <ErrorState error={cloneSource.error} onRetry={cloneSource.reload} />
  }

  if (cloneFrom && (!cloneReady || cloneSource.loading)) {
    return <LoadingState label="Loading player clone..." />
  }

  return (
    <form className="space-y-6" onSubmit={handleSubmit}>
      <PageHeader
        eyebrow="Player"
        title={cloneFrom ? 'Clone player' : 'Create player'}
        subtitle="Name, position, team, and age. Skills stay on the player skills page after you save."
      />

      {cloneFrom && cloneReady ? (
        <StatusBanner
          tone="info"
          title="Cloned draft"
          message={`${cloneSource.data?.name || 'This player'} is loaded as a new player. Adjust identity fields, then save — skills are not copied.`}
        />
      ) : null}

      {validationError ? <StatusBanner tone="error" title="Check the form" message={validationError} /> : null}
      {createAction.error ? (
        <StatusBanner tone="error" title="Could not create player" message={createAction.error.message} />
      ) : null}

      <Panel title="Player details">
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Name">
            <TextInput
              value={form.name}
              onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))}
              aria-label="Name"
              autoComplete="off"
            />
          </Field>
          <Field label="Position">
            <SelectInput
              value={form.position}
              onChange={(event) => setForm((current) => ({ ...current, position: event.target.value }))}
              aria-label="Position"
            >
              <option value="">Select position</option>
              {PLAYER_POSITIONS.map((position) => (
                <option key={position} value={position}>
                  {position}
                </option>
              ))}
            </SelectInput>
          </Field>
          <Field label="Team" hint="Leave empty for a free agent">
            <SelectInput
              value={form.team_id}
              onChange={(event) => setForm((current) => ({ ...current, team_id: event.target.value }))}
              aria-label="Team"
            >
              <option value="">No team</option>
              {(teams.data || []).map((team) => (
                <option key={team.id} value={team.id}>
                  {teamLabel(team)}
                </option>
              ))}
            </SelectInput>
          </Field>
          <Field label="Age">
            <TextInput
              type="number"
              min="15"
              max="60"
              value={form.age}
              onChange={(event) => setForm((current) => ({ ...current, age: event.target.value }))}
              aria-label="Age"
            />
          </Field>
        </div>
      </Panel>

      <div className="flex flex-wrap items-center gap-3">
        <ActionButton type="submit" disabled={createAction.loading}>
          {createAction.loading ? 'Creating…' : 'Create player'}
        </ActionButton>
        <Link to="/players" className="text-sm text-link hover:text-link-hover">
          Cancel
        </Link>
      </div>
    </form>
  )
}

export default CreatePlayer
