/*
 * FILE GUIDE — WorldFileDialog.jsx
 * What this is: In-app picker for Save World, Load World, and Save as Template.
 * What the user sees: Modal listing managed saves/templates with a name field.
 * API endpoints: Used by parent; lists come from /api/world/saves and /templates
 */
import { useEffect, useMemo, useRef, useState } from 'react'

import {
  ActionButton,
  AuthoringDialog,
  Field,
  TextInput,
  useConfirmDialog,
  usePromptDialog,
} from './AuthoringKit.jsx'
import {
  deleteWorld,
  downloadWorld,
  fetchSaves,
  fetchTemplates,
  renameWorld,
} from '../lib/world.js'

/**
 * Modal file picker for managed .sim saves and templates.
 *
 * mode: 'save' | 'load' | 'template' | 'import'
 */
export default function WorldFileDialog({
  open,
  mode = 'save',
  initialName = '',
  busy = false,
  error = null,
  onClose,
  onConfirm,
  onListsChanged,
}) {
  const [name, setName] = useState(initialName)
  const [saves, setSaves] = useState([])
  const [templates, setTemplates] = useState([])
  const [selectedPath, setSelectedPath] = useState('')
  const [listError, setListError] = useState(null)
  const [loadingLists, setLoadingLists] = useState(false)
  const [manageBusy, setManageBusy] = useState(false)
  const [manageError, setManageError] = useState(null)
  const [importFile, setImportFile] = useState(null)
  const [loadAfterImport, setLoadAfterImport] = useState(true)
  const fileInputRef = useRef(null)
  const { requestConfirm, confirmDialog } = useConfirmDialog()
  const { requestPrompt, promptDialog } = usePromptDialog()

  async function reloadLists() {
    setLoadingLists(true)
    setListError(null)
    try {
      if (mode === 'load' || mode === 'import') {
        const [nextSaves, nextTemplates] = await Promise.all([fetchSaves(), fetchTemplates()])
        setSaves(nextSaves)
        setTemplates(nextTemplates)
      } else if (mode === 'save') {
        setSaves(await fetchSaves())
      } else {
        setTemplates(await fetchTemplates())
      }
      onListsChanged?.()
    } catch (err) {
      setListError(err.message || 'Failed to list files.')
    } finally {
      setLoadingLists(false)
    }
  }

  useEffect(() => {
    if (!open) return
    setName(initialName || '')
    setSelectedPath('')
    setManageError(null)
    setImportFile(null)
    setLoadAfterImport(true)
    let cancelled = false
    ;(async () => {
      if (cancelled) return
      await reloadLists()
    })()
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, mode, initialName])

  const selectedSave = saves.find((item) => item.path === selectedPath)
  const selectedTemplate = templates.find((item) => item.path === selectedPath)
  const selectedIsTemplate = Boolean(selectedTemplate)
  const selectedBuiltin = Boolean(selectedTemplate?.builtin)
  const selectedItem = selectedSave || selectedTemplate

  const title =
    mode === 'save'
      ? 'Save World'
      : mode === 'template'
        ? 'Save as Template'
        : mode === 'import'
          ? 'Import World'
          : 'Load World'
  const confirmLabel =
    mode === 'save'
      ? 'Save'
      : mode === 'template'
        ? 'Save Template'
        : mode === 'import'
          ? loadAfterImport
            ? 'Import & Load'
            : 'Import'
          : selectedIsTemplate
            ? 'Create from Template'
            : 'Load'

  const files = useMemo(() => {
    if (mode === 'save') return saves
    if (mode === 'template') return templates
    return []
  }, [mode, saves, templates])

  function handleConfirm() {
    if (mode === 'load') {
      onConfirm?.({
        path: selectedPath,
        newName: selectedIsTemplate ? name.trim() : null,
        isTemplate: selectedIsTemplate,
      })
      return
    }
    if (mode === 'import') {
      onConfirm?.({
        file: importFile,
        name: name.trim() || null,
        loadImmediately: loadAfterImport,
      })
      return
    }
    onConfirm?.({ name: name.trim() })
  }

  async function handleRename() {
    if (!selectedPath || selectedBuiltin) return
    const next = await requestPrompt({
      title: 'Rename',
      message: 'Rename to:',
      defaultValue: selectedItem?.name || '',
      confirmLabel: 'Rename',
    })
    if (!next || !next.trim()) return
    setManageBusy(true)
    setManageError(null)
    try {
      await renameWorld(selectedPath, next.trim())
      setSelectedPath('')
      await reloadLists()
    } catch (err) {
      setManageError(err.message || 'Rename failed.')
    } finally {
      setManageBusy(false)
    }
  }

  async function handleDelete() {
    if (!selectedPath || selectedBuiltin) return
    const confirmed = await requestConfirm({
      title: 'Delete file?',
      message: `Delete “${selectedItem?.name || selectedPath}”? This cannot be undone.`,
      confirmLabel: 'Delete',
      tone: 'danger',
    })
    if (!confirmed) {
      return
    }
    setManageBusy(true)
    setManageError(null)
    try {
      await deleteWorld(selectedPath)
      setSelectedPath('')
      await reloadLists()
    } catch (err) {
      setManageError(err.message || 'Delete failed.')
    } finally {
      setManageBusy(false)
    }
  }

  function handleExport() {
    if (!selectedPath) return
    downloadWorld(selectedPath)
  }

  const canConfirm =
    mode === 'load'
      ? Boolean(selectedPath) && (!selectedIsTemplate || Boolean(name.trim()))
      : mode === 'import'
        ? Boolean(importFile)
        : Boolean(name.trim())

  const showManage = mode === 'load' && Boolean(selectedPath)

  return (
    <>
    <AuthoringDialog
      open={open}
      title={title}
      message={
        mode === 'save'
          ? 'Saves to the managed saves folder as a .sim file.'
          : mode === 'template'
            ? 'Copies the current world into the templates folder.'
            : mode === 'import'
              ? 'Import a .sim (or zip with one .sim) into saves, then optionally load it.'
              : 'Pick a save to load, or a template to copy into a new game. Manage user files below.'
      }
    >
      <div className="w-full space-y-4">
        {error || listError || manageError ? (
          <p className="text-sm text-rose-300">{error || listError || manageError}</p>
        ) : null}

        {mode === 'import' ? (
          <>
            <Field label="World file (.sim or .zip)">
              <input
                ref={fileInputRef}
                type="file"
                accept=".sim,.zip,application/zip"
                disabled={busy}
                onChange={(event) => {
                  const file = event.target.files?.[0] || null
                  setImportFile(file)
                  if (file && !name) {
                    setName(file.name.replace(/\.(sim|zip)$/i, ''))
                  }
                }}
                className="block w-full text-sm text-ink-muted file:mr-3 file:border file:border-rule file:bg-paper-deep file:px-3 file:py-2 file:text-ink"
              />
            </Field>
            <Field label="Save as name">
              <TextInput value={name} onChange={(event) => setName(event.target.value)} disabled={busy} />
            </Field>
            <label className="flex items-center gap-2 text-sm text-ink-muted">
              <input
                type="checkbox"
                checked={loadAfterImport}
                disabled={busy}
                onChange={(event) => setLoadAfterImport(event.target.checked)}
              />
              Load immediately after import
            </label>
          </>
        ) : null}

        {mode === 'load' ? (
          <>
            <div className="max-h-40 space-y-1 overflow-y-auto">
              <p className="mb-1 text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Saves</p>
              {loadingLists ? <p className="text-xs text-ink-faint">Loading...</p> : null}
              {!loadingLists && saves.length === 0 ? <p className="text-xs text-ink-faint">No saves.</p> : null}
              {saves.map((item) => (
                <button
                  key={item.path}
                  type="button"
                  onClick={() => {
                    setSelectedPath(item.path)
                    setName(item.name || '')
                  }}
                  className={[
                    'w-full rounded-lg border px-3 py-2 text-left text-sm',
                    selectedPath === item.path
                      ? 'border-link bg-paper-deep text-ink'
                      : 'border-rule text-ink-muted',
                  ].join(' ')}
                >
                  {item.name}
                </button>
              ))}
            </div>
            <div className="max-h-40 space-y-1 overflow-y-auto">
              <p className="mb-1 text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Templates</p>
              {templates.map((item) => (
                <button
                  key={item.path}
                  type="button"
                  onClick={() => {
                    setSelectedPath(item.path)
                    setName(`${item.name || 'World'} Game`)
                  }}
                  className={[
                    'w-full rounded-lg border px-3 py-2 text-left text-sm',
                    selectedPath === item.path
                      ? 'border-link bg-paper-deep text-ink'
                      : 'border-rule text-ink-muted',
                  ].join(' ')}
                >
                  {item.name}
                  {item.builtin ? (
                    <span className="ml-2 text-[10px] uppercase tracking-wider text-ink-faint">Built-in</span>
                  ) : (
                    <span className="ml-2 text-[10px] uppercase tracking-wider text-ink-faint">Template</span>
                  )}
                </button>
              ))}
            </div>
            {selectedIsTemplate ? (
              <Field label="New game name">
                <TextInput value={name} onChange={(event) => setName(event.target.value)} disabled={busy} />
              </Field>
            ) : null}
            {showManage ? (
              <div className="flex flex-wrap gap-2">
                <ActionButton disabled={busy || manageBusy} onClick={handleExport}>
                  Export
                </ActionButton>
                <ActionButton disabled={busy || manageBusy || selectedBuiltin} onClick={handleRename}>
                  Rename
                </ActionButton>
                <ActionButton disabled={busy || manageBusy || selectedBuiltin} onClick={handleDelete}>
                  Delete
                </ActionButton>
              </div>
            ) : null}
          </>
        ) : null}

        {mode === 'save' || mode === 'template' ? (
          <>
            <Field label={mode === 'template' ? 'Template name' : 'Save name'}>
              <TextInput value={name} onChange={(event) => setName(event.target.value)} disabled={busy} />
            </Field>
            {files.length > 0 ? (
              <div className="max-h-36 space-y-1 overflow-y-auto">
                <p className="mb-1 text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">
                  Existing
                </p>
                {files.map((item) => (
                  <button
                    key={item.path}
                    type="button"
                    onClick={() => setName(item.name || item.filename || '')}
                    className="w-full border border-rule px-3 py-2 text-left text-sm text-ink-muted hover:border-rule-strong"
                  >
                    {item.name}
                    {item.builtin ? (
                      <span className="ml-2 text-[10px] uppercase tracking-wider text-ink-faint">Built-in</span>
                    ) : (
                      <span className="ml-2 text-[10px] uppercase tracking-wider text-ink-faint">Template</span>
                    )}
                  </button>
                ))}
              </div>
            ) : null}
          </>
        ) : null}

        <div className="flex flex-wrap gap-3">
          <ActionButton tone="accent" disabled={busy || manageBusy || !canConfirm} onClick={handleConfirm}>
            {busy ? 'Working...' : confirmLabel}
          </ActionButton>
          <ActionButton disabled={busy || manageBusy} onClick={onClose}>
            Cancel
          </ActionButton>
        </div>
      </div>
    </AuthoringDialog>
    {confirmDialog}
    {promptDialog}
    </>
  )
}
