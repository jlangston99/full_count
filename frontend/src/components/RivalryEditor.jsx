/*
 * FILE GUIDE — RivalryEditor.jsx
 * What this is: Commissioner wizard for naming and removing rival clubs (SIM-307).
 * What the user sees: On the team editor, authored rivals with Remove, plus Name a rival club / Add rivalry.
 * API endpoints: GET /api/teams/:id/profile, GET /api/teams/picker;
 *   POST /api/teams/:id/rivals and DELETE /api/teams/:id/rivals/:rivalTeamId.
 */
import { useState } from 'react'
import { Link } from 'react-router-dom'

import { Panel } from './AppSection.jsx'
import { ActionButton, Field, SelectInput, StatusBanner } from './AuthoringKit.jsx'
import { deleteJson, postJson, useJson } from '../lib/api.js'
import { teamName } from '../lib/format.js'

/**
 * Add and remove commissioner-authored rival pairs. Lives on the team editor.
 */
export default function RivalryEditor({ teamId }) {
  const profile = useJson(`/api/teams/${teamId}/profile`, { deps: [teamId] })
  const clubPicker = useJson('/api/teams/picker', { deps: [teamId] })
  const [rivalForTeam, setRivalForTeam] = useState(teamId)
  const [rivalTeamId, setRivalTeamId] = useState('')
  const [rivalBusy, setRivalBusy] = useState(false)
  const [rivalError, setRivalError] = useState('')
  const [rivalNotice, setRivalNotice] = useState('')

  if (rivalForTeam !== teamId) {
    setRivalForTeam(teamId)
    setRivalTeamId('')
    setRivalError('')
    setRivalNotice('')
  }

  const authoredRivals = profile.data?.rivals?.items || []
  const authoredRivalIds = new Set(authoredRivals.map((rival) => rival.team_id))
  const rivalOptions = (clubPicker.data || []).filter(
    (club) => String(club.id) !== String(teamId) && !authoredRivalIds.has(club.id) && !club.is_national,
  )
  const selectedRivalId = rivalOptions.some((club) => String(club.id) === rivalTeamId)
    ? rivalTeamId
    : String(rivalOptions[0]?.id || '')

  async function addRival(event) {
    event.preventDefault()
    if (!selectedRivalId) {
      setRivalError('Choose another club.')
      return
    }
    setRivalBusy(true)
    setRivalError('')
    setRivalNotice('')
    try {
      const result = await postJson(`/api/teams/${teamId}/rivals`, {
        rival_team_id: Number(selectedRivalId),
      })
      const label = result.rival?.display_name || 'that club'
      setRivalNotice(
        result.already_authored ? `${label} is already a rival.` : `Named ${label} as a rival.`,
      )
      setRivalTeamId('')
      profile.reload()
    } catch (actionError) {
      setRivalError(actionError?.message || 'Rivalry was refused.')
    } finally {
      setRivalBusy(false)
    }
  }

  async function removeRival(otherTeamId) {
    setRivalBusy(true)
    setRivalError('')
    setRivalNotice('')
    try {
      await deleteJson(`/api/teams/${teamId}/rivals/${otherTeamId}`)
      setRivalNotice('Rivalry removed.')
      profile.reload()
    } catch (actionError) {
      setRivalError(actionError?.message || 'Rivalry could not be removed.')
    } finally {
      setRivalBusy(false)
    }
  }

  return (
    <Panel
      title="Rivals"
      subtitle="Commissioner-authored pairs. The sim does not name rivals from results."
      collapsible={false}
    >
      {profile.loading && !profile.data ? <p className="text-sm text-ink-muted">Loading rivals…</p> : null}
      {profile.error ? (
        <StatusBanner tone="error" title="Rivals unavailable" message={profile.error.message} />
      ) : null}
      {authoredRivals.length ? (
        <ul className="space-y-2">
          {authoredRivals.map((rival) => (
            <li key={rival.pair_id} className="flex flex-wrap items-center justify-between gap-2">
              <Link
                to={`/teams/${rival.team_id}`}
                className="text-sm font-semibold text-link hover:text-link-hover"
              >
                {teamName(rival)}
              </Link>
              <ActionButton
                type="button"
                tone="danger"
                disabled={rivalBusy}
                aria-label={`Remove rivalry with ${teamName(rival)}`}
                onClick={() => removeRival(rival.team_id)}
              >
                Remove
              </ActionButton>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-ink-muted">No authored rival.</p>
      )}
      <form className="mt-4 space-y-3 border-t border-rule pt-4" onSubmit={addRival}>
        <Field label="Name a rival club">
          <SelectInput
            aria-label="Rival club"
            value={selectedRivalId}
            onChange={(event) => {
              setRivalTeamId(event.target.value)
              setRivalError('')
              setRivalNotice('')
            }}
          >
            {rivalOptions.length ? (
              rivalOptions.map((club) => (
                <option key={club.id} value={String(club.id)}>
                  {teamName(club)}
                </option>
              ))
            ) : (
              <option value="">No other clubs available</option>
            )}
          </SelectInput>
        </Field>
        {rivalError ? <StatusBanner tone="error" title="Rivalry refused" message={rivalError} /> : null}
        {rivalNotice ? <StatusBanner tone="success" title="Rivalry" message={rivalNotice} /> : null}
        <ActionButton type="submit" tone="accent" disabled={rivalBusy || !selectedRivalId}>
          {rivalBusy ? 'Saving…' : 'Add rivalry'}
        </ActionButton>
      </form>
    </Panel>
  )
}
