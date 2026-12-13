/*
 * FILE GUIDE — WorldGate.jsx
 * What this is: Startup screen to Continue, Load, or start a New world from a template.
 * What the user sees: Continue / Load / New Game before entering the commissioner shell.
 * API endpoints: GET /api/world/status, /templates, /saves; POST /api/world/continue|new|load
 */
import { useEffect, useMemo, useState } from 'react'
import { Navigate, useNavigate } from 'react-router-dom'

import { ActionButton, Field, TextInput, useConfirmDialog } from '../components/AuthoringKit.jsx'
import BackendDownBanner from '../components/BackendDownBanner.jsx'
import BackendUnreachableShell from '../components/BackendUnreachableShell.jsx'
import { LoadingState } from '../components/AppSection.jsx'
import { clearJsonCache, refreshAfterSim, setJsonCacheSaveId } from '../lib/api.js'
import { APP_DISPLAY_NAME } from '../lib/branding.js'
import { isBackendUnreachableError } from '../lib/devRecovery.js'
import { formatSimWhen } from '../lib/format.js'
import {
  continueWorld,
  fetchSaves,
  fetchTemplates,
  fetchWorldStatus,
  loadWorld,
  newWorld,
} from '../lib/world.js'

const MODES = {
  home: 'home',
  new: 'new',
  load: 'load',
}

/**
 * Startup gate — shown when no world is active (or user navigates to /gate).
 */
export default function WorldGate() {
  const navigate = useNavigate()
  const [status, setStatus] = useState(null)
  const [templates, setTemplates] = useState([])
  const [saves, setSaves] = useState([])
  const [mode, setMode] = useState(MODES.home)
  const [worldName, setWorldName] = useState('Worldwide Federation')
  const [templateId, setTemplateId] = useState('empty')
  const [selectedPath, setSelectedPath] = useState('')
  const [templateNewName, setTemplateNewName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [loading, setLoading] = useState(true)
  const { requestConfirm, confirmDialog } = useConfirmDialog()

  async function reload() {
    setLoading(true)
    setError(null)
    setLoadError(null)
    try {
      const [nextStatus, nextTemplates, nextSaves] = await Promise.all([
        fetchWorldStatus(),
        fetchTemplates(),
        fetchSaves(),
      ])
      setStatus(nextStatus)
      setTemplates(nextTemplates)
      setSaves(nextSaves)
      if (nextTemplates[0] && !nextTemplates.some((item) => item.id === templateId)) {
        setTemplateId(nextTemplates[0].id)
      }
    } catch (err) {
      setLoadError(err || new Error('Failed to load world status.'))
      setError(err?.message || 'Failed to load world status.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    reload()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const selectedSave = useMemo(
    () => saves.find((item) => item.path === selectedPath) || templates.find((item) => item.path === selectedPath),
    [saves, templates, selectedPath],
  )
  const selectedIsTemplate = Boolean(templates.find((item) => item.path === selectedPath))

  async function enterWorld(worldStatus) {
    clearJsonCache()
    if (worldStatus) {
      setJsonCacheSaveId(worldStatus)
    }
    refreshAfterSim()
    navigate('/', { replace: true })
  }

  async function handleContinue() {
    setBusy(true)
    setError(null)
    try {
      const status = await continueWorld()
      await enterWorld(status)
    } catch (err) {
      setError(err.message || 'Could not continue the previous world.')
    } finally {
      setBusy(false)
    }
  }

  async function handleNew() {
    if (!worldName.trim()) {
      setError('Enter a world name.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const status = await newWorld({
        name: worldName.trim(),
        templateId,
        confirmDiscard: true,
        overwrite: false,
      })
      await enterWorld(status)
    } catch (err) {
      if (err.code === 'exists' || err.payload?.detail?.code === 'exists') {
        const ok = await requestConfirm({
          title: 'Overwrite save?',
          message: `A save named "${worldName.trim()}" already exists. Overwrite it?`,
        })
        if (ok) {
          try {
            const status = await newWorld({
              name: worldName.trim(),
              templateId,
              confirmDiscard: true,
              overwrite: true,
            })
            await enterWorld(status)
            return
          } catch (retryErr) {
            setError(retryErr.message || 'Could not create world.')
            return
          }
        }
      }
      setError(err.message || 'Could not create world.')
    } finally {
      setBusy(false)
    }
  }

  async function handleLoad() {
    if (!selectedPath) {
      setError('Select a save or template.')
      return
    }
    if (selectedIsTemplate && !templateNewName.trim()) {
      setError('Enter a name for the new game created from this template.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const status = await loadWorld({
        path: selectedPath,
        newName: selectedIsTemplate ? templateNewName.trim() : null,
        confirmDiscard: true,
        overwrite: false,
      })
      await enterWorld(status)
    } catch (err) {
      if (err.code === 'exists' || err.payload?.detail?.code === 'exists') {
        const ok = await requestConfirm({
          title: 'Overwrite save?',
          message: 'That save name already exists. Overwrite it?',
        })
        if (ok) {
          try {
            const status = await loadWorld({
              path: selectedPath,
              newName: selectedIsTemplate ? templateNewName.trim() : null,
              confirmDiscard: true,
              overwrite: true,
            })
            await enterWorld(status)
            return
          } catch (retryErr) {
            setError(retryErr.message || 'Could not load world.')
            return
          }
        }
      }
      setError(err.message || 'Could not load world.')
    } finally {
      setBusy(false)
    }
  }

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper text-ink">
        <LoadingState label="Checking worlds..." />
      </div>
    )
  }

  // world/status (or templates/saves) non-JSON 502 — recoverable shell, not blank fatal (SIM-462).
  if (!status && isBackendUnreachableError(loadError)) {
    return (
      <BackendUnreachableShell
        error={loadError}
        checking={loading}
        onRetry={() => {
          void reload()
        }}
        heading="Cannot reach world status"
      />
    )
  }

  // If a world is already active and user didn't choose a sub-mode, go to the shell.
  if (status?.has_active && mode === MODES.home) {
    return <Navigate to="/" replace />
  }

  return (
    <div className="min-h-screen bg-paper text-ink">
      <div className="mx-auto flex min-h-screen w-full max-w-3xl flex-col justify-center px-4 py-10">
        <p className="text-[11px] font-semibold uppercase tracking-[0.28em] text-ink-faint">{APP_DISPLAY_NAME}</p>
        <h1 className="mt-3 font-display text-3xl font-bold text-ink">Choose a world</h1>
        <p className="mt-2 max-w-xl text-sm leading-6 text-ink-muted">
          Continue your last save, load an existing .sim, or start a new game from a template.
        </p>

        <div className="mt-4">
          <BackendDownBanner />
        </div>

        {error ? <p className="mt-4 border border-danger/40 bg-danger-soft px-4 py-3 text-sm text-danger">{error}</p> : null}

        {mode === MODES.home ? (
          <div className="mt-8 grid gap-3 sm:grid-cols-3">
            <ActionButton
              tone="accent"
              className="!py-4"
              disabled={busy || !status?.can_continue}
              onClick={handleContinue}
            >
              Continue
            </ActionButton>
            <ActionButton className="!py-4" disabled={busy} onClick={() => setMode(MODES.load)}>
              Load World
            </ActionButton>
            <ActionButton className="!py-4" disabled={busy} onClick={() => setMode(MODES.new)}>
              New Game
            </ActionButton>
          </div>
        ) : null}

        {mode === MODES.new ? (
          <div className="mt-8 space-y-5 border border-rule bg-paper-raised p-5">
            <Field label="World name">
              <TextInput value={worldName} onChange={(event) => setWorldName(event.target.value)} />
            </Field>
            <div className="space-y-2">
              <p className="text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Template</p>
              <div className="grid gap-2">
                {templates.map((item) => (
                  <button
                    key={item.path || item.id}
                    type="button"
                    onClick={() => setTemplateId(item.id)}
                    className={[
                      'border px-4 py-3 text-left transition',
                      templateId === item.id
                        ? 'border-link bg-paper-deep'
                        : 'border-rule hover:border-rule-strong',
                    ].join(' ')}
                  >
                    <p className="text-sm font-semibold text-ink">
                      {item.name}
                      {item.builtin ? (
                        <span className="ml-2 text-[10px] font-normal uppercase tracking-wider text-ink-faint">
                          Built-in
                        </span>
                      ) : (
                        <span className="ml-2 text-[10px] font-normal uppercase tracking-wider text-ink-faint">
                          Template
                        </span>
                      )}
                    </p>
                    {item.description ? <p className="mt-1 text-xs text-ink-muted">{item.description}</p> : null}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex flex-wrap gap-3">
              <ActionButton tone="accent" disabled={busy} onClick={handleNew}>
                {busy ? 'Creating...' : 'Create World'}
              </ActionButton>
              <ActionButton disabled={busy} onClick={() => setMode(MODES.home)}>
                Back
              </ActionButton>
            </div>
          </div>
        ) : null}

        {mode === MODES.load ? (
          <div className="mt-8 space-y-5 border border-rule bg-paper-raised p-5">
            <div className="space-y-2">
              <p className="text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Saves</p>
              <div className="max-h-48 space-y-1 overflow-y-auto">
                {saves.length === 0 ? <p className="text-sm text-ink-faint">No saves yet.</p> : null}
                {saves.map((item) => (
                  <button
                    key={item.path}
                    type="button"
                    onClick={() => {
                      setSelectedPath(item.path)
                      setTemplateNewName('')
                    }}
                    className={[
                      'w-full border px-3 py-2.5 text-left text-sm transition',
                      selectedPath === item.path
                        ? 'border-link bg-paper-deep text-ink'
                        : 'border-rule text-ink-muted hover:border-rule-strong',
                    ].join(' ')}
                  >
                    <span className="font-medium">{item.name}</span>
                    <span className="mt-0.5 block text-[11px] text-ink-faint">
                      {formatSimWhen(item)}
                    </span>
                  </button>
                ))}
              </div>
            </div>
            <div className="space-y-2">
              <p className="text-xs font-semibold uppercase tracking-[0.24em] text-ink-faint">Templates</p>
              <div className="max-h-48 space-y-1 overflow-y-auto">
                {templates.map((item) => (
                  <button
                    key={item.path}
                    type="button"
                    onClick={() => {
                      setSelectedPath(item.path)
                      setTemplateNewName(item.name || 'New World')
                    }}
                    className={[
                      'w-full border px-3 py-2.5 text-left text-sm transition',
                      selectedPath === item.path
                        ? 'border-link bg-paper-deep text-ink'
                        : 'border-rule text-ink-muted hover:border-rule-strong',
                    ].join(' ')}
                  >
                    <span className="font-medium">{item.name}</span>
                    {item.builtin ? (
                      <span className="ml-2 text-[10px] uppercase tracking-wider text-ink-faint">Built-in</span>
                    ) : (
                      <span className="ml-2 text-[10px] uppercase tracking-wider text-ink-faint">Template</span>
                    )}
                    {item.description ? (
                      <span className="mt-0.5 block text-[11px] text-ink-faint">{item.description}</span>
                    ) : null}
                  </button>
                ))}
              </div>
            </div>
            {selectedIsTemplate ? (
              <Field label="New game name" hint={selectedSave?.name ? `From ${selectedSave.name}` : null}>
                <TextInput value={templateNewName} onChange={(event) => setTemplateNewName(event.target.value)} />
              </Field>
            ) : null}
            <div className="flex flex-wrap gap-3">
              <ActionButton tone="accent" disabled={busy || !selectedPath} onClick={handleLoad}>
                {busy ? 'Loading...' : 'Load'}
              </ActionButton>
              <ActionButton disabled={busy} onClick={() => setMode(MODES.home)}>
                Back
              </ActionButton>
            </div>
          </div>
        ) : null}

        {status?.saves_dir ? (
          <p className="mt-8 text-[11px] text-ink-faint">
            Saves: {status.saves_dir}
            <br />
            Templates: {status.templates_dir}
          </p>
        ) : null}
        {confirmDialog}
      </div>
    </div>
  )
}
