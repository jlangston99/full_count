/*
 * FILE GUIDE — BallparkAuthoringForm.jsx
 * What this is: Shared commissioner form for creating/editing ballparks.
 * API endpoints: POST /api/parks/derive-factors, POST /api/parks/derive-dimensions
 */
import { useMemo, useState } from 'react'

import { AuthoringDensity, Field, FieldGrid, SearchableSelect, SelectInput, StatusBanner, TextInput } from '../components/AuthoringKit.jsx'
import { LogoPathAutofillField } from '../components/LogoPathAutofillField.jsx'
import { TeamLocationFields } from '../components/TeamLocationFields.jsx'
import { getJson, postJson } from '../lib/api.js'
import {
  FACTOR_ROWS,
  FENCE_ROWS,
} from '../lib/ballparkAuthoring.js'

function updateNested(setForm, section, key, value) {
  setForm((current) => ({
    ...current,
    [section]: {
      ...current[section],
      [key]: value,
    },
  }))
}

/**
 * Dropdown to add assignments; selected items listed below with remove.
 */
function AssignmentPicker({ label, options, selectedIds, onChange, hint }) {
  const selectedSet = useMemo(() => new Set((selectedIds || []).map(String)), [selectedIds])
  const selectedRows = useMemo(() => {
    const byId = new Map((options || []).map((option) => [String(option.value), option]))
    return (selectedIds || []).map((id) => {
      const key = String(id)
      return byId.get(key) || { value: id, label: `ID ${id}` }
    })
  }, [options, selectedIds])
  const available = useMemo(
    () => (options || []).filter((option) => !selectedSet.has(String(option.value))),
    [options, selectedSet],
  )

  return (
    <Field label={label} hint={hint || 'Selected items rotate in order between home/host games.'}>
      <SearchableSelect
        value=""
        options={available}
        onChange={(value) => {
          if (!value) return
          const nextId = Number(value)
          if (!Number.isFinite(nextId) || selectedSet.has(String(nextId))) return
          onChange([...(selectedIds || []), nextId])
        }}
        placeholder={`Add ${label.toLowerCase().replace(/^assigned\s+/i, '')}…`}
        emptyMessage={available.length ? 'No matches' : 'All options assigned'}
      />
      {selectedRows.length ? (
        <ul className="mt-3 space-y-1.5">
          {selectedRows.map((row) => (
            <li
              key={String(row.value)}
              className="flex items-center justify-between gap-2 border border-rule bg-paper-deep px-3 py-2 text-sm text-ink"
            >
              <span className="min-w-0 truncate">{row.label}</span>
              <button
                type="button"
                className="shrink-0 text-xs font-semibold uppercase tracking-[0.14em] text-danger hover:brightness-110"
                onClick={() =>
                  onChange((selectedIds || []).filter((id) => String(id) !== String(row.value)))
                }
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-sm text-ink-muted">None selected yet.</p>
      )}
    </Field>
  )
}

const fenceInputClass =
  'w-full min-w-0 px-1.5 py-1 text-center text-xs tabular-nums'

export default function BallparkAuthoringForm({
  form,
  setForm,
  teamOptions = [],
  tournamentOptions = [],
}) {
  const [deriveNotice, setDeriveNotice] = useState(null)
  const [deriveError, setDeriveError] = useState(null)

  async function fillFromCity() {
    setDeriveError(null)
    setDeriveNotice(null)
    if (!String(form.city || '').trim() || !String(form.country || '').trim()) {
      setDeriveError('Enter a city and country before filling defaults.')
      return
    }
    try {
      const params = new URLSearchParams({
        city: String(form.city).trim(),
        country: String(form.country).trim(),
      })
      const payload = await getJson(`/api/parks/city-defaults?${params}`)
      const nextFactors = { ...form.park_factors }
      for (const row of FACTOR_ROWS) {
        nextFactors[row.key] = String(payload.park_factors?.[row.key] ?? 100)
        nextFactors[`${row.key}_lhb`] = String(payload.park_factors?.[`${row.key}_lhb`] ?? 100)
        nextFactors[`${row.key}_rhb`] = String(payload.park_factors?.[`${row.key}_rhb`] ?? 100)
      }
      const nextFences = { ...form.fence_distances_ft }
      for (const row of FENCE_ROWS) {
        nextFences[row.key] = String(payload.fence_distances_ft?.[row.key] ?? nextFences[row.key])
      }
      setForm((current) => ({
        ...current,
        name: current.name || payload.suggested_name || current.name,
        altitude_ft: String(payload.altitude_ft ?? 0),
        park_factors: nextFactors,
        fence_distances_ft: nextFences,
      }))
      const parts = ['Filled factors and altitude from the city.']
      if (payload.existing_park_id) {
        parts.push('A park already exists for this city — saving another one will be rejected.')
      }
      if (payload.altitude_ft && payload.matched_seed) {
        parts.push('Altitude stacks on top of the seeded factors.')
      }
      setDeriveNotice(parts.join(' '))
    } catch (error) {
      setDeriveError(error.message || 'Could not load city defaults.')
    }
  }

  async function deriveFromDimensions() {
    setDeriveError(null)
    setDeriveNotice(null)
    try {
      const payload = await postJson('/api/parks/derive-factors', {
        fence_distances_ft: form.fence_distances_ft,
        fence_heights_ft: form.fence_heights_ft,
      })
      const nextFactors = { ...form.park_factors }
      for (const row of FACTOR_ROWS) {
        nextFactors[row.key] = String(payload.park_factors[row.key] ?? 100)
        nextFactors[`${row.key}_lhb`] = String(payload.park_factors[`${row.key}_lhb`] ?? 100)
        nextFactors[`${row.key}_rhb`] = String(payload.park_factors[`${row.key}_rhb`] ?? 100)
      }
      setForm((current) => ({ ...current, park_factors: nextFactors }))
      setDeriveNotice('Park factors updated from dimensions.')
    } catch (error) {
      setDeriveError(error.message || 'Could not derive factors.')
    }
  }

  async function deriveFromFactors() {
    setDeriveError(null)
    setDeriveNotice(null)
    try {
      const payload = await postJson('/api/parks/derive-dimensions', {
        park_factors: form.park_factors,
      })
      const nextFences = { ...form.fence_distances_ft }
      for (const row of FENCE_ROWS) {
        nextFences[row.key] = String(payload.fence_distances_ft[row.key] ?? nextFences[row.key])
      }
      setForm((current) => ({ ...current, fence_distances_ft: nextFences }))
      setDeriveNotice('Fence distances updated from park factors.')
    } catch (error) {
      setDeriveError(error.message || 'Could not derive dimensions.')
    }
  }

  return (
    <AuthoringDensity>
    <div className="space-y-4">
      {deriveNotice ? <StatusBanner tone="success">{deriveNotice}</StatusBanner> : null}
      {deriveError ? <StatusBanner tone="error">{deriveError}</StatusBanner> : null}

      <FieldGrid>
        <Field label="Stadium name">
          <TextInput value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} />
        </Field>
        <TeamLocationFields
          country={form.country}
          city={form.city}
          onCountryChange={(country) => setForm((current) => ({ ...current, country }))}
          onCityChange={(city) => setForm((current) => ({ ...current, city }))}
        />
      </FieldGrid>

      <div className="flex flex-wrap items-end justify-between gap-3">
        <p className="max-w-xl text-xs text-ink-muted">
          Optional city defaults copy a known park template and elevation. Altitude is an extra engine factor. Capacity is atmosphere only — games do not simulate sellouts.
        </p>
        <button type="button" className="text-xs font-semibold uppercase tracking-[0.16em] text-link hover:text-link-hover" onClick={fillFromCity}>
          Fill from city
        </button>
      </div>

      <FieldGrid>
        <Field label="Altitude (ft)" hint="0 = sea level. Extra factor on top of the table below.">
          <TextInput
            value={form.altitude_ft}
            onChange={(event) => setForm((current) => ({ ...current, altitude_ft: event.target.value }))}
            inputMode="numeric"
          />
        </Field>
        <Field label="Capacity" hint="Shown for atmosphere. Not used in simulation.">
          <TextInput
            value={form.capacity}
            onChange={(event) => setForm((current) => ({ ...current, capacity: event.target.value }))}
            inputMode="numeric"
            placeholder="Optional"
          />
        </Field>
        <Field label="Logo path" hint="Optional. Leave blank to try a disk match.">
          <LogoPathAutofillField
            folder="ballparks"
            name={form.name}
            nickOrAbbr={form.city}
            logoPath={form.logo_path}
            onLogoPathChange={(value) => setForm((current) => ({ ...current, logo_path: value }))}
            placeholder="logos/ballparks/stadium.png"
          />
        </Field>
      </FieldGrid>

      <Field label="Authoring mode" hint="Choose whether factors or dimensions drive the save.">
        <SelectInput
          value={form.authoring_mode}
          onChange={(event) => setForm((current) => ({ ...current, authoring_mode: event.target.value }))}
        >
          <option value="factors">Park factors first (derive dimensions)</option>
          <option value="dimensions">Dimensions first (derive factors)</option>
        </SelectInput>
      </Field>

      <div className="border border-rule bg-paper-deep p-4">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="text-sm font-semibold text-ink">Park factors</p>
            <p className="text-xs text-ink-muted">100 = league average. LHB/RHB splits included.</p>
          </div>
          {form.authoring_mode === 'dimensions' ? (
            <button type="button" className="text-xs font-semibold uppercase tracking-[0.16em] text-link hover:text-link-hover" onClick={deriveFromDimensions}>
              Derive from dimensions
            </button>
          ) : null}
        </div>
        <div className="overflow-x-auto">
          <table className="min-w-full text-left text-sm">
            <thead>
              <tr className="border-b border-rule text-xs uppercase tracking-[0.18em] text-ink-faint">
                <th className="py-2 pr-4">Stat</th>
                <th className="py-2 pr-4">Overall</th>
                <th className="py-2 pr-4">LHB</th>
                <th className="py-2">RHB</th>
              </tr>
            </thead>
            <tbody>
              {FACTOR_ROWS.map((row) => (
                <tr key={row.key} className="border-b border-rule">
                  <td className="py-2 pr-4 font-medium text-ink">{row.label}</td>
                  <td className="py-2 pr-4">
                    <TextInput
                      value={form.park_factors[row.key]}
                      onChange={(event) => updateNested(setForm, 'park_factors', row.key, event.target.value)}
                    />
                  </td>
                  <td className="py-2 pr-4">
                    <TextInput
                      value={form.park_factors[`${row.key}_lhb`]}
                      onChange={(event) => updateNested(setForm, 'park_factors', `${row.key}_lhb`, event.target.value)}
                    />
                  </td>
                  <td className="py-2">
                    <TextInput
                      value={form.park_factors[`${row.key}_rhb`]}
                      onChange={(event) => updateNested(setForm, 'park_factors', `${row.key}_rhb`, event.target.value)}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {form.authoring_mode === 'factors' ? (
          <button type="button" className="mt-4 text-xs font-semibold uppercase tracking-[0.16em] text-link hover:text-link-hover" onClick={deriveFromFactors}>
            Derive dimensions from factors
          </button>
        ) : null}
      </div>

      <div className="border border-rule bg-paper-deep p-4">
        <div className="mb-3">
          <p className="text-sm font-semibold text-ink">Fence distances & heights</p>
          <p className="text-xs text-ink-muted">
            Left to right like the field (LF Pole → RF Pole). Distances in feet; heights used when deriving factors.
          </p>
        </div>
        <div className="flex w-full gap-1 overflow-x-auto">
          {FENCE_ROWS.map((row) => (
            <div
              key={row.key}
              className="min-w-0 flex-1 basis-0 border border-rule bg-paper-raised px-1 py-1.5"
            >
              <p className="truncate text-center text-[9px] font-semibold uppercase tracking-[0.08em] text-ink-faint">
                {row.label}
              </p>
              <label className="mt-1 block">
                <span className="block text-center text-[8px] uppercase tracking-[0.12em] text-ink-faint">ft</span>
                <TextInput
                  className={fenceInputClass}
                  value={form.fence_distances_ft[row.key]}
                  onChange={(event) => updateNested(setForm, 'fence_distances_ft', row.key, event.target.value)}
                  inputMode="numeric"
                  aria-label={`${row.label} distance`}
                />
              </label>
              <label className="mt-1 block">
                <span className="block text-center text-[8px] uppercase tracking-[0.12em] text-ink-faint">ht</span>
                <TextInput
                  className={fenceInputClass}
                  value={form.fence_heights_ft[`${row.key}_height`]}
                  onChange={(event) =>
                    updateNested(setForm, 'fence_heights_ft', `${row.key}_height`, event.target.value)
                  }
                  inputMode="numeric"
                  aria-label={`${row.label} height`}
                />
              </label>
            </div>
          ))}
        </div>
      </div>

      <FieldGrid columns={2}>
        <AssignmentPicker
          label="Assigned teams"
          options={teamOptions}
          selectedIds={form.team_ids}
          onChange={(team_ids) => setForm((current) => ({ ...current, team_ids }))}
        />
        <AssignmentPicker
          label="Assigned tournaments"
          options={tournamentOptions}
          selectedIds={form.tournament_ids}
          onChange={(tournament_ids) => setForm((current) => ({ ...current, tournament_ids }))}
        />
      </FieldGrid>
    </div>
    </AuthoringDensity>
  )
}
