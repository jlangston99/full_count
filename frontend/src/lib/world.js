/*
 * FILE GUIDE — world.js
 * What this is: Thin API helpers for save/load/new world endpoints.
 * What the user sees: Used by the startup gate and Authoring world dialogs.
 * API endpoints: /api/world/*
 */
import { apiFetch, checkApiHealth, getJson, postJson, SAVE_REQUEST_TIMEOUT_MS } from './api.js'

export function fetchWorldStatus() {
  return getJson('/api/world/status')
}

export function fetchSaves() {
  return getJson('/api/world/saves')
}

export function fetchTemplates() {
  return getJson('/api/world/templates')
}

export function checkBackendReachable() {
  return checkApiHealth()
}

export function saveWorld(name) {
  return postJson(
    '/api/world/save',
    { name: name || null },
    { timeoutMs: SAVE_REQUEST_TIMEOUT_MS },
  )
}

export function saveAsTemplate(name) {
  return postJson('/api/world/save-as-template', { name })
}

export function newWorld({ name, templateId, confirmDiscard = false, overwrite = false }) {
  return postJson('/api/world/new', {
    name,
    template_id: templateId,
    confirm_discard: confirmDiscard,
    overwrite,
  })
}

export function loadWorld({ path, newName = null, confirmDiscard = false, overwrite = false }) {
  return postJson('/api/world/load', {
    path,
    new_name: newName,
    confirm_discard: confirmDiscard,
    overwrite,
  })
}

export function continueWorld() {
  return postJson('/api/world/continue', {})
}

export function deleteWorld(path) {
  return postJson('/api/world/delete', { path })
}

export function renameWorld(path, newName) {
  return postJson('/api/world/rename', { path, new_name: newName })
}

export function importWorld({
  file,
  dest = 'saves',
  name = null,
  overwrite = false,
  confirmDiscard = false,
  loadImmediately = false,
}) {
  const form = new FormData()
  form.append('file', file)
  form.append('dest', dest)
  if (name) form.append('name', name)
  form.append('overwrite', overwrite ? 'true' : 'false')
  form.append('confirm_discard', confirmDiscard ? 'true' : 'false')
  form.append('load_immediately', loadImmediately ? 'true' : 'false')
  return apiFetch('/api/world/import', { method: 'POST', body: form })
}

export function exportWorldUrl(path) {
  const base = import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, '') ?? ''
  return `${base}/api/world/export?path=${encodeURIComponent(path)}`
}

export function downloadWorld(path) {
  const anchor = document.createElement('a')
  anchor.href = exportWorldUrl(path)
  anchor.download = ''
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
}

export function isNeedsSaveError(error) {
  if (!error) return false
  if (error.code === 'needs_save') return true
  try {
    const detail = error.payload?.detail
    return detail?.code === 'needs_save'
  } catch {
    return false
  }
}
