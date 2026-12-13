/*
 * FILE GUIDE — CreateRegions.jsx
 * What this is: Authoring UI to create/edit/delete league regions (OG 8 + user-defined)
 *   plus per-save activate/deactivate (SIM-496 scrub rules).
 * What the user sees: Name field, seed-from-template (incl. taxonomy leaves), country
 *   checklist, existing list with Active/Inactive toggles for the current save.
 * API endpoints: GET/POST/PATCH/DELETE /api/regions/custom, GET /api/regions?scope=all,
 *   GET /api/regions/activation, POST activate/deactivate/reset, GET /api/nations
 */
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { ActionButton, Field, SelectInput, TextInput, useConfirmDialog } from '../components/AuthoringKit.jsx'
import { clearJsonCache, deleteJson, patchJson, postJson, useJson } from '../lib/api.js'
import {
  REGION_LIST_SORT_AZ,
  REGION_LIST_SORT_SIZE,
  sortRegionsList,
} from '../lib/regionListSort.js'

/**
 * Create / manage regions used by Create League and player sourcing.
 */
function CreateRegions() {
  const regionsQuery = useJson('/api/regions?scope=all')
  const customsQuery = useJson('/api/regions/custom')
  const activationQuery = useJson('/api/regions/activation')
  const nationsQuery = useJson('/api/nations')

  const [name, setName] = useState('')
  const [selected, setSelected] = useState(() => new Set())
  const [seedRegion, setSeedRegion] = useState('')
  const [editingId, setEditingId] = useState(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState(null)
  const [error, setError] = useState(null)
  const [listSort, setListSort] = useState(REGION_LIST_SORT_AZ)
  const { requestConfirm, confirmDialog } = useConfirmDialog()

  const regions = customsQuery.data || []
  const sortedRegions = useMemo(() => sortRegionsList(regions, listSort), [regions, listSort])
  const activation = activationQuery.data
  const activationConfigured = Boolean(activation?.configured)
  const taxonomySeeds = activation?.taxonomy_seeds || []

  const { seedRegionOptions, nationNames } = useMemo(() => {
    const nations = (nationsQuery.data || [])
      .map((nation) => nation?.name)
      .filter(Boolean)
      .sort((a, b) => a.localeCompare(b))
    const options = []
    const seen = new Set()
    // World = all countries; then every editable region (OG 8 + user-created).
    options.push({ name: 'World', kind: 'region' })
    seen.add('World')
    for (const region of regions) {
      if (!region?.name || seen.has(region.name)) continue
      seen.add(region.name)
      options.push({ name: region.name, kind: 'custom_region', id: region.id })
    }
    // Fallback: any catalog region not already listed (e.g. before ensure runs).
    for (const row of regionsQuery.data || []) {
      if (row?.kind !== 'region' || !row.name || seen.has(row.name)) continue
      seen.add(row.name)
      options.push({ name: row.name, kind: 'region' })
    }
    // Taxonomy leaf templates remain available to seed membership (SIM-496).
    for (const leaf of taxonomySeeds) {
      if (!leaf?.name || seen.has(leaf.name)) continue
      seen.add(leaf.name)
      options.push({ name: leaf.name, kind: 'taxonomy_leaf', id: leaf.id })
    }
    return { seedRegionOptions: options, nationNames: nations }
  }, [regionsQuery.data, nationsQuery.data, regions, taxonomySeeds])

  const nationsBySeedSource = useMemo(() => {
    const map = new Map()
    for (const nation of nationsQuery.data || []) {
      if (!nation?.name) continue
      const key = nation.league_region || ''
      if (!map.has(key)) map.set(key, [])
      map.get(key).push(nation.name)
    }
    for (const region of regions) {
      if (!region?.name) continue
      map.set(region.name, [...(region.nation_names || [])])
    }
    for (const leaf of taxonomySeeds) {
      if (!leaf?.name) continue
      map.set(leaf.name, [...(leaf.nation_names || [])])
    }
    return map
  }, [nationsQuery.data, regions, taxonomySeeds])

  const loading =
    regionsQuery.loading || customsQuery.loading || nationsQuery.loading || activationQuery.loading
  const loadError =
    regionsQuery.error || customsQuery.error || nationsQuery.error || activationQuery.error

  function refreshAll() {
    clearJsonCache('/api/regions')
    customsQuery.reload()
    regionsQuery.reload()
    activationQuery.reload()
  }

  function resetForm() {
    setName('')
    setSelected(new Set())
    setSeedRegion('')
    setEditingId(null)
    setError(null)
  }

  function toggleNation(nationName) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(nationName)) next.delete(nationName)
      else next.add(nationName)
      return next
    })
  }

  function seedFromRegion() {
    if (!seedRegion) return
    if (seedRegion === 'World') {
      setSelected(new Set(nationNames))
      return
    }
    const names = nationsBySeedSource.get(seedRegion) || []
    setSelected((prev) => {
      const next = new Set(prev)
      names.forEach((nationName) => next.add(nationName))
      return next
    })
  }

  function startEdit(region) {
    setEditingId(region.id)
    setName(region.name || '')
    setSelected(new Set(region.nation_names || []))
    setSeedRegion('')
    setMessage(null)
    setError(null)
  }

  async function saveRegion() {
    setBusy(true)
    setError(null)
    setMessage(null)
    const payload = {
      name: name.trim(),
      nation_names: [...selected].sort((a, b) => a.localeCompare(b)),
    }
    try {
      if (editingId != null) {
        await patchJson(`/api/regions/custom/${editingId}`, payload)
        setMessage(`Updated region “${payload.name}”.`)
      } else {
        await postJson('/api/regions/custom', payload)
        setMessage(`Created region “${payload.name}”.`)
      }
      resetForm()
      refreshAll()
    } catch (requestError) {
      setError(requestError?.message || String(requestError))
    } finally {
      setBusy(false)
    }
  }

  async function removeRegion(region) {
    const confirmed = await requestConfirm({
      title: 'Delete region?',
      message: `Delete region “${region.name}”? Leagues that reference it keep the name string.`,
      confirmLabel: 'Delete',
      tone: 'danger',
    })
    if (!confirmed) {
      return
    }
    setBusy(true)
    setError(null)
    try {
      await deleteJson(`/api/regions/custom/${region.id}`)
      if (editingId === region.id) resetForm()
      setMessage(`Deleted “${region.name}”.`)
      refreshAll()
    } catch (requestError) {
      setError(requestError?.message || String(requestError))
    } finally {
      setBusy(false)
    }
  }

  async function setRegionActive(region, makeActive) {
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      const path = makeActive
        ? '/api/regions/activation/activate'
        : '/api/regions/activation/deactivate'
      await postJson(path, { name: region.name })
      setMessage(
        makeActive
          ? `Activated “${region.name}” for this save.`
          : `Deactivated “${region.name}” for this save (template kept).`,
      )
      refreshAll()
    } catch (requestError) {
      setError(requestError?.message || String(requestError))
    } finally {
      setBusy(false)
    }
  }

  async function resetActivation() {
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      await postJson('/api/regions/activation/reset', {})
      setMessage('Cleared per-save activation — selectors show the full catalog again.')
      refreshAll()
    } catch (requestError) {
      setError(requestError?.message || String(requestError))
    } finally {
      setBusy(false)
    }
  }

  if (loading && !customsQuery.data) {
    return <LoadingState label="Loading regions…" />
  }
  if (loadError) {
    return <ErrorState error={loadError} />
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Regions"
        subtitle="Templates are shared; activate only the regions this save uses. Deactivate scrubs selectors without deleting templates or league data."
        actions={
          <Link to="/create-league" className="text-sm text-cyan-300 hover:text-cyan-200">
            Create League →
          </Link>
        }
      />

      {message ? (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-100">
          {message}
        </div>
      ) : null}
      {error ? (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-100">{error}</div>
      ) : null}

      <Panel
        title="This save’s active regions"
        subtitle={
          activationConfigured
            ? 'League create and rankings filters use the active set (plus regions already used by leagues).'
            : 'Not configured yet — selectors still show the full catalog (legacy behavior).'
        }
        action={
          activationConfigured ? (
            <ActionButton type="button" onClick={resetActivation} disabled={busy}>
              Clear activation
            </ActionButton>
          ) : null
        }
      >
        <p className="text-sm text-slate-400">
          {activationConfigured
            ? `${(activation?.active_names || []).length} active · ${(activation?.relevant_names || []).length} kept as relevant`
            : 'Use Activate / Deactivate on a region below to scrub this save.'}
        </p>
      </Panel>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
        <Panel
          title={editingId != null ? 'Edit region' : 'Create region'}
          subtitle="Seed from any template (including taxonomy leaves). A country may belong to multiple regions."
        >
          <div className="space-y-4">
            <Field label="Name" hint="Required — must not match World, an existing region, or a country">
              <TextInput
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="North Atlantic"
              />
            </Field>
            <div className="flex flex-wrap items-end gap-3">
              <Field label="Add all from region" className="min-w-[220px] flex-1">
                <SelectInput value={seedRegion} onChange={(event) => setSeedRegion(event.target.value)}>
                  <option value="">Select a region…</option>
                  {seedRegionOptions.map((option) => (
                    <option key={`${option.kind}-${option.id ?? option.name}`} value={option.name}>
                      {option.kind === 'taxonomy_leaf' ? `${option.name} (template)` : option.name}
                    </option>
                  ))}
                </SelectInput>
              </Field>
              <ActionButton type="button" onClick={seedFromRegion} disabled={!seedRegion || busy}>
                Add countries
              </ActionButton>
              <ActionButton
                type="button"
                onClick={() => setSelected(new Set())}
                disabled={!selected.size || busy}
              >
                Clear
              </ActionButton>
            </div>
            <div>
              <div className="mb-2 flex items-center justify-between gap-3">
                <span className="text-xs font-semibold uppercase tracking-[0.24em] text-slate-400">
                  Countries ({selected.size})
                </span>
              </div>
              <div className="max-h-[420px] overflow-y-auto rounded-xl border border-slate-800 bg-slate-950/50 p-3">
                <div className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
                  {nationNames.map((nationName) => {
                    const checked = selected.has(nationName)
                    return (
                      <label
                        key={nationName}
                        className={[
                          'flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm',
                          checked ? 'bg-cyan-400/10 text-cyan-100' : 'text-slate-300 hover:bg-slate-800/60',
                        ].join(' ')}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleNation(nationName)}
                          className="rounded border-slate-600"
                        />
                        <span className="truncate">{nationName}</span>
                      </label>
                    )
                  })}
                </div>
              </div>
            </div>
            <div className="flex flex-wrap gap-3">
              <ActionButton type="button" onClick={saveRegion} disabled={busy || !name.trim()}>
                {editingId != null ? 'Save changes' : 'Create region'}
              </ActionButton>
              {editingId != null ? (
                <ActionButton type="button" onClick={resetForm} disabled={busy}>
                  Cancel edit
                </ActionButton>
              ) : null}
            </div>
          </div>
        </Panel>

        <Panel
          title="Existing regions"
          subtitle="Templates stay available here. Activate/deactivate only changes this save’s selectors."
          action={
            <label className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.24em] text-slate-400">
              Sort
              <SelectInput
                value={listSort}
                onChange={(event) => setListSort(event.target.value)}
                className="min-w-[160px] text-sm font-normal normal-case tracking-normal"
                aria-label="Sort existing regions"
              >
                <option value={REGION_LIST_SORT_AZ}>A–Z</option>
                <option value={REGION_LIST_SORT_SIZE}>By size</option>
              </SelectInput>
            </label>
          }
        >
          {sortedRegions.length === 0 ? (
            <p className="text-sm text-slate-400">No regions yet.</p>
          ) : (
            <ul className="space-y-3">
              {sortedRegions.map((region) => {
                const isActive = region.active !== false
                return (
                  <li
                    key={region.id}
                    className="rounded-xl border border-slate-800 bg-slate-950/40 px-4 py-3"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <div className="font-semibold text-slate-100">{region.name}</div>
                          <span
                            className={[
                              'rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.16em]',
                              isActive
                                ? 'bg-emerald-500/15 text-emerald-200'
                                : 'bg-slate-700/60 text-slate-400',
                            ].join(' ')}
                          >
                            {activationConfigured ? (isActive ? 'Active' : 'Inactive') : 'All'}
                          </span>
                        </div>
                        <div className="mt-1 text-xs text-slate-500">
                          {(region.nation_names || []).length} countries
                          {(region.nation_names || []).length
                            ? ` — ${(region.nation_names || []).slice(0, 6).join(', ')}${
                                region.nation_names.length > 6 ? '…' : ''
                              }`
                            : ''}
                        </div>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {isActive ? (
                          <ActionButton
                            type="button"
                            onClick={() => setRegionActive(region, false)}
                            disabled={busy}
                          >
                            Deactivate
                          </ActionButton>
                        ) : (
                          <ActionButton
                            type="button"
                            onClick={() => setRegionActive(region, true)}
                            disabled={busy}
                          >
                            Activate
                          </ActionButton>
                        )}
                        <ActionButton type="button" onClick={() => startEdit(region)} disabled={busy}>
                          Edit
                        </ActionButton>
                        <ActionButton type="button" onClick={() => removeRegion(region)} disabled={busy}>
                          Delete
                        </ActionButton>
                      </div>
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </Panel>
      </div>

      <div className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-800/80 pt-4">
        <ActionButton type="button" onClick={saveRegion} disabled={busy || !name.trim()}>
          {editingId != null ? 'Save changes' : 'Create region'}
        </ActionButton>
      </div>
      {confirmDialog}
    </div>
  )
}

export default CreateRegions
