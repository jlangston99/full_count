/*
 * FILE GUIDE — CreateNation.jsx
 * What this is: Compact form to create a nation (blank or cloneFrom).
 * API endpoints: GET /api/nations/geography-profile, GET /api/nations/:id, POST /api/nations
 */
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { ActionButton, Field, SelectInput, StatusBanner, TextInput } from '../components/AuthoringKit.jsx'
import { postJson, useApiAction, useJson } from '../lib/api.js'
import {
  buildNationCreatePayload,
  formFromNationClone,
  validateNationCreateForm,
} from '../lib/nationCreate.js'
import { useDebouncedValue } from '../lib/useDebouncedValue.js'

const QUALITY_OPTIONS = [
  ['0', '0 — Non-Existent'],
  ['1', '1 — Poor'],
  ['2', '2 — Bad'],
  ['3', '3 — Average'],
  ['4', '4 — Good'],
  ['5', '5 — Great'],
  ['6', '6 — Elite'],
]

function CreateNation() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const cloneFrom = searchParams.get('cloneFrom')
  const [form, setForm] = useState({ name: '', abbreviation: '', baseball_quality: '0' })
  const [cloneReady, setCloneReady] = useState(!cloneFrom)
  const cloneApplied = useRef(false)
  const [abbreviationTouched, setAbbreviationTouched] = useState(false)
  const [validationError, setValidationError] = useState(null)
  const cloneSource = useJson(cloneFrom ? `/api/nations/${cloneFrom}` : null, {
    enabled: Boolean(cloneFrom),
    deps: [cloneFrom],
  })
  const debouncedName = useDebouncedValue(form.name.trim(), 250)
  const profile = useJson(
    debouncedName ? `/api/nations/geography-profile?name=${encodeURIComponent(debouncedName)}` : null,
    { deps: [debouncedName] },
  )
  const matched = Boolean(profile.data?.matched)
  const createAction = useApiAction((payload) => postJson('/api/nations', payload))

  useEffect(() => {
    if (!cloneFrom || !cloneSource.data || cloneApplied.current) return
    cloneApplied.current = true
    setForm(formFromNationClone(cloneSource.data))
    setAbbreviationTouched(true)
    setCloneReady(true)
  }, [cloneFrom, cloneSource.data])

  useEffect(() => {
    if (!matched || abbreviationTouched) return
    setForm((current) => ({ ...current, abbreviation: profile.data.abbreviation || '' }))
  }, [matched, abbreviationTouched, profile.data])

  function updateName(value) {
    setAbbreviationTouched(false)
    setForm((current) => ({ ...current, name: value }))
  }

  async function handleSubmit(event) {
    event.preventDefault()
    const error = validateNationCreateForm(form, { profileMatched: matched })
    if (error) {
      setValidationError(error)
      return
    }
    setValidationError(null)
    try {
      const result = await createAction.execute(buildNationCreatePayload(form))
      if (result?.id) navigate(`/nations/${result.id}`)
    } catch {
      // The status banner reads createAction.error.
    }
  }

  if (cloneFrom && cloneSource.error) {
    return <ErrorState error={cloneSource.error} onRetry={cloneSource.reload} />
  }

  if (cloneFrom && (!cloneReady || cloneSource.loading)) {
    return <LoadingState label="Loading nation clone..." />
  }

  const profileHint = matched
    ? `${profile.data.name} · ${profile.data.region || 'region on file'}`
    : null

  return (
    <form className="space-y-6" onSubmit={handleSubmit}>
      <PageHeader
        eyebrow="Nation"
        title={cloneFrom ? 'Clone nation' : 'Create nation'}
        subtitle="Name, abbreviation, and baseball quality. A geography match fills abbreviation and region data, and creates the national-team shell."
      />

      {cloneFrom && cloneReady ? (
        <StatusBanner
          tone="info"
          title="Cloned draft"
          message={`${cloneSource.data?.name || 'This nation'} is loaded as a new nation. Change the name before you save — nation names must be unique.`}
        />
      ) : null}

      {validationError ? <StatusBanner tone="error" title="Check the form" message={validationError} /> : null}
      {createAction.error ? (
        <StatusBanner tone="error" title="Could not create nation" message={createAction.error.message} />
      ) : null}

      <Panel title="Nation details">
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Name" hint={profileHint}>
            <TextInput
              value={form.name}
              onChange={(event) => updateName(event.target.value)}
              aria-label="Name"
              autoComplete="off"
            />
          </Field>
          <Field label="Abbreviation" hint={matched ? 'From the geography profile' : null}>
            <TextInput
              value={form.abbreviation}
              disabled={matched}
              onChange={(event) => {
                setAbbreviationTouched(true)
                setForm((current) => ({ ...current, abbreviation: event.target.value }))
              }}
              aria-label="Abbreviation"
              autoComplete="off"
            />
          </Field>
          <Field label="Baseball quality (0–6)">
            <SelectInput
              value={form.baseball_quality}
              onChange={(event) => setForm((current) => ({ ...current, baseball_quality: event.target.value }))}
              aria-label="Baseball quality"
            >
              {QUALITY_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </SelectInput>
          </Field>
        </div>
      </Panel>

      <div className="flex flex-wrap items-center gap-3">
        <ActionButton type="submit" disabled={createAction.loading}>
          {createAction.loading ? 'Creating…' : 'Create nation'}
        </ActionButton>
        <Link to="/nations" className="text-sm text-link hover:text-link-hover">
          Cancel
        </Link>
      </div>
    </form>
  )
}

export default CreateNation
