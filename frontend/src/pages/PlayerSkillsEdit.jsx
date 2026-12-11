/*
 * FILE GUIDE — PlayerSkillsEdit.jsx
 * What this is: Editor for player skill ratings.
 * What the user sees: Per-skill inputs with save button, validation, broadsheet chrome.
 * API endpoints: GET /api/players/:id; PATCH /api/players/:id/skills
 */
// --- Section: Imports ---
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { EmptyState, ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { ActionButton, Field, StatusBanner, TextInput } from '../components/AuthoringKit.jsx'
import { patchJson, useApiAction, useJson } from '../lib/api.js'
import { isPitcher, isTwoWayPlayer, skillLabel } from '../lib/format.js'
import {
  buildSkillsPayload,
  skillFieldsForPosition,
  skillMaxPot,
  skillsFormFromRow,
  validatePlayerSkillsForm,
} from '../lib/playerSkillsForm.js'

/**
 * Player skills rating editor page.
 */
function PlayerSkillsEdit() {
  const { playerId } = useParams()
  const player = useJson(`/api/players/${playerId}`, { deps: [playerId] })
  const latestSkills = player.data?.skills_history?.[0]
  const [form, setForm] = useState(null)
  const [notice, setNotice] = useState('')
  const [showValidation, setShowValidation] = useState(false)
  const saveAction = useApiAction((payload) => patchJson(`/api/players/${playerId}/skills`, payload))

  const activeForm = form ?? (latestSkills ? skillsFormFromRow(latestSkills) : null)
  const maxPot = skillMaxPot(player.data?.max_pot)
  const skillFields = useMemo(
    () => skillFieldsForPosition(player.data?.position, isPitcher, isTwoWayPlayer(player.data)),
    [player.data?.position, player.data?.is_two_way],
  )
  const validation = useMemo(
    () => validatePlayerSkillsForm(activeForm, skillFields, maxPot),
    [activeForm, skillFields, maxPot],
  )

  function updateField(key, value) {
    setForm((current) => ({ ...(current ?? activeForm), [key]: value }))
    setNotice('')
  }

  async function handleSave() {
    if (!activeForm) {
      return
    }

    setShowValidation(true)
    if (!validation.ok) {
      setNotice('')
      return
    }

    setNotice('')
    const payload = buildSkillsPayload(activeForm, skillFields)

    try {
      await saveAction.execute(payload)
      setNotice('Skills saved. Ratings now match this season snapshot.')
      setForm(null)
      setShowValidation(false)
      player.reload()
    } catch {
      setNotice('')
    }
  }

  if (player.loading && !player.data) {
    return <LoadingState label="Loading player skills editor..." />
  }

  if (player.error) {
    return <ErrorState error={player.error} onRetry={player.reload} />
  }

  if (!player.data) {
    return <EmptyState title="Player missing" description="The requested player could not be found." />
  }

  if (!latestSkills || !activeForm) {
    return (
      <EmptyState
        title="No skills on file"
        description="This player does not have a scouting snapshot to edit yet."
      />
    )
  }

  const rangeHint = `1–${maxPot}`

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Edit Skills"
        title={player.data.name}
        subtitle="Update scouting grades for a specific season. Overall is recalculated on save."
        actions={
          <Link
            to={`/players/${playerId}`}
            className="inline-flex border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
          >
            View player
          </Link>
        }
      />

      {saveAction.error ? (
        <StatusBanner tone="error" title="Save failed" message={saveAction.error.message} />
      ) : null}
      {showValidation && validation.message ? (
        <StatusBanner tone="error" title="Invalid skills" message={validation.message} />
      ) : null}
      {notice ? <StatusBanner tone="success" title="Saved" message={notice} /> : null}

      <Panel
        title="Season snapshot"
        subtitle={`Edit the latest available skill row. Ratings must be ${rangeHint} (capped by this player’s max potential).`}
      >
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          <Field label="Season">
            <TextInput value={activeForm.season} disabled />
          </Field>
          {skillFields.map((field) => {
            const fieldError = showValidation ? validation.fieldErrors[field] : null
            return (
              <Field key={field} label={skillLabel(field)} hint={rangeHint}>
                <TextInput
                  type="number"
                  min="1"
                  max={String(maxPot)}
                  inputMode="numeric"
                  aria-invalid={Boolean(fieldError)}
                  className={fieldError ? 'border-danger focus:border-danger focus:ring-danger/30' : ''}
                  value={activeForm[field]}
                  onChange={(event) => updateField(field, event.target.value)}
                />
                {fieldError ? <p className="text-xs text-danger">{fieldError}</p> : null}
              </Field>
            )
          })}
        </div>

        <div className="mt-6 flex flex-wrap items-center gap-3 border-t border-rule pt-4">
          <ActionButton
            tone="accent"
            onClick={handleSave}
            disabled={saveAction.loading || (showValidation && !validation.ok)}
          >
            {saveAction.loading ? 'Saving…' : 'Save skills'}
          </ActionButton>
          <Link
            to={`/players/${playerId}`}
            className="inline-flex border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
          >
            Cancel
          </Link>
        </div>
      </Panel>
    </div>
  )
}

export default PlayerSkillsEdit
