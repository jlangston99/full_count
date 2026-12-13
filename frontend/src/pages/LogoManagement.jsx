/*
 * FILE GUIDE — LogoManagement.jsx
 * What this is: Settings → Logo Management (SIM-354 + SIM-536 visual variants).
 * What the user sees: Overview (+ Naming Rules + staging badges), Browse,
 *   Organize Logos (SIM-398 + SIM-564 variant groups), Folder Manager (SIM-395), Import/toPNG,
 *   Duplicates (exact/soft/visual), Operations, LM Settings (SIM-541).
 * API: overview, assets, categories, memberships, naming-rules, settings,
 *   proposals, duplicates (+ soft + variants/index), operations, apply, scan,
 *   convert-png
 */
import { useCallback, useEffect, useMemo, useState } from 'react'

import { ErrorState, LoadingState, PageHeader, Panel } from '../components/AppSection.jsx'
import { ActionButton, HelpTip, StatusBanner, useConfirmDialog } from '../components/AuthoringKit.jsx'
import PillBadge from '../components/PillBadge.jsx'
import { deleteJson, getJson, patchJson, postJson, putJson } from '../lib/api.js'

const FAMILY_LABELS = {
  location: 'Location / nickname',
  letter: 'Letter / cap',
  object: 'Object / theme',
}

const SECTIONS = [
  { id: 'overview', label: 'Overview' },
  { id: 'browse', label: 'Browse Logos' },
  { id: 'organize', label: 'Organize Logos' },
  { id: 'folders', label: 'Folder Manager' },
  { id: 'import', label: 'Import Logos' },
  { id: 'duplicates', label: 'Duplicates' },
  { id: 'operations', label: 'Operations' },
  { id: 'settings', label: 'Settings' },
]

const STATUS_TONES = {
  Active: 'success',
  Historical: 'accent',
  New: 'warning',
  Error: 'danger',
  'In Review': 'warning',
  Organized: 'success',
  Excluded: 'default',
}

const PROPOSAL_STATUS_TONES = {
  pending: 'warning',
  uncertain: 'warning',
  ready_to_apply: 'success',
  rejected: 'danger',
  deferred: 'default',
  applied: 'success',
  failed: 'danger',
  skipped: 'default',
}

const OPERATION_STATUS_TONES = {
  pending: 'default',
  running: 'warning',
  paused: 'warning',
  completed: 'success',
  failed: 'danger',
  cancelled: 'default',
  rolling_back: 'warning',
  rolled_back: 'accent',
}

function apiBase() {
  return import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, '') ?? ''
}

function thumbUrl(assetId) {
  return `${apiBase()}/api/logo-management/assets/${assetId}/thumbnail`
}

function libraryThumbUrl(contentHash) {
  return `${apiBase()}/api/logo-management/library-thumb/${contentHash}`
}

/** XL selection controls — UAT prefers too big over too small. */
const XL_CHECKBOX_CLASS = 'h-7 w-7 shrink-0 accent-ink'
const XL_RADIO_CLASS = 'h-7 w-7 shrink-0 accent-ink'

function ImportPanel({ overview, onReloadOverview }) {
  const [sourcesText, setSourcesText] = useState('')
  const [useNewLibrary, setUseNewLibrary] = useState(true)
  const [sessionId, setSessionId] = useState(null)
  const [session, setSession] = useState(null)
  const [preview, setPreview] = useState(null)
  const [job, setJob] = useState(overview?.import_job || null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const [confirmLarge, setConfirmLarge] = useState(false)
  const settingsConvert = overview?.settings?.convert || {}
  const settingsWatch =
    settingsConvert.default_watch_path ||
    overview?.staging?.convert_queue_path ||
    ''
  const [convertPaths, setConvertPaths] = useState(settingsWatch)
  const [convertRemoveBg, setConvertRemoveBg] = useState(Boolean(settingsConvert.remove_background))
  const [convertDeleteOriginal, setConvertDeleteOriginal] = useState(
    Boolean(settingsConvert.delete_original),
  )
  const [convertCaps, setConvertCaps] = useState(null)
  const [watchPath, setWatchPath] = useState(settingsWatch)
  const [watchStatus, setWatchStatus] = useState(null)
  const [defaultsHydrated, setDefaultsHydrated] = useState(false)

  const reloadSession = useCallback(async (id) => {
    if (!id) return null
    const data = await getJson(`/api/logo-management/import/sessions/${id}`)
    setSession(data)
    return data
  }, [])

  const nextImportJob = overview?.import_job || null
  const [seenImportJob, setSeenImportJob] = useState(nextImportJob)
  if (nextImportJob !== seenImportJob) {
    setSeenImportJob(nextImportJob)
    setJob(nextImportJob)
    if (nextImportJob?.session_id) {
      setSessionId(nextImportJob.session_id)
    }
  }

  useEffect(() => {
    if (!sessionId) return undefined
    let cancelled = false
    const handle = setTimeout(() => {
      reloadSession(sessionId).catch(() => {
        if (!cancelled) setSession(null)
      })
    }, 0)
    return () => {
      cancelled = true
      clearTimeout(handle)
    }
  }, [sessionId, reloadSession])

  useEffect(() => {
    if (defaultsHydrated) return
    const watch =
      overview?.settings?.convert?.default_watch_path ||
      overview?.staging?.convert_queue_path ||
      ''
    if (!watch && !overview?.settings) return
    if (watch) {
      setWatchPath((prev) => prev || watch)
      setConvertPaths((prev) => prev || watch)
    }
    if (overview?.settings?.convert) {
      setConvertRemoveBg(Boolean(overview.settings.convert.remove_background))
      setConvertDeleteOriginal(Boolean(overview.settings.convert.delete_original))
    }
    setDefaultsHydrated(true)
  }, [overview?.settings, overview?.staging?.convert_queue_path, defaultsHydrated])

  useEffect(() => {
    getJson('/api/logo-management/convert-png')
      .then((caps) => {
        setConvertCaps(caps)
        if (caps?.default_watch_path) {
          setWatchPath((prev) => prev || caps.default_watch_path)
          setConvertPaths((prev) => prev || caps.default_watch_path)
        }
        if (caps?.watch) setWatchStatus(caps.watch)
      })
      .catch(() => setConvertCaps(null))
  }, [])

  useEffect(() => {
    if (!watchStatus?.running) return undefined
    const id = setInterval(() => {
      getJson('/api/logo-management/convert-png/watch')
        .then((data) => setWatchStatus(data))
        .catch(() => {})
    }, 2000)
    return () => clearInterval(id)
  }, [watchStatus?.running])

  useEffect(() => {
    if (!job?.running) return undefined
    const id = setInterval(async () => {
      try {
        const status = await getJson('/api/logo-management/import')
        setJob(status.job)
        if (status.job?.session_id) {
          setSessionId(status.job.session_id)
          await reloadSession(status.job.session_id)
        }
        if (onReloadOverview) await onReloadOverview()
      } catch {
        /* ignore poll errors */
      }
    }, 1500)
    return () => clearInterval(id)
  }, [job?.running, onReloadOverview, reloadSession])

  async function handleScan() {
    setBusy(true)
    setNotice(null)
    setPreview(null)
    try {
      const sources = sourcesText
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean)
      const result = await postJson('/api/logo-management/import/scan', {
        sources,
        use_new_library: useNewLibrary,
        generate_proposals: true,
      })
      setJob(result.job)
      if (result.job?.session_id) setSessionId(result.job.session_id)
      setNotice({
        tone: 'success',
        title: 'Import scan started',
        message: 'Detecting known assets and queuing proposals — never assigns to teams/leagues.',
      })
      if (onReloadOverview) await onReloadOverview()
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Import scan failed',
        message: err?.message || 'Could not start import scan.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handleCancel() {
    setBusy(true)
    try {
      const result = await postJson('/api/logo-management/import/cancel')
      setJob(result.job)
      if (onReloadOverview) await onReloadOverview()
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Cancel failed',
        message: err?.message || 'Could not cancel import.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handlePreview() {
    if (!sessionId) return
    setBusy(true)
    setNotice(null)
    try {
      const data = await postJson(`/api/logo-management/import/sessions/${sessionId}/preview`, {})
      setPreview(data)
      setConfirmLarge(false)
      setNotice({
        tone: data.collision_count ? 'warning' : 'success',
        title: 'Import preview ready',
        message: data.message,
      })
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Preview failed',
        message: err?.message || 'Could not preview import apply.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handleApply() {
    if (!sessionId) return
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson(`/api/logo-management/import/sessions/${sessionId}/apply`, {
        confirm: Boolean(preview?.requires_confirm ? confirmLarge : true),
      })
      setJob(result.job)
      setNotice({
        tone: 'success',
        title: 'Import apply started',
        message: 'Copying into managed library with operation history. Entity logos unchanged.',
      })
      if (onReloadOverview) await onReloadOverview()
      await reloadSession(sessionId)
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Apply failed',
        message: err?.message || 'Could not start import apply.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handleConvertPng() {
    setBusy(true)
    setNotice(null)
    try {
      const paths = convertPaths
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean)
      const result = await postJson('/api/logo-management/convert-png', {
        paths,
        remove_background: convertRemoveBg,
        delete_original: convertDeleteOriginal,
      })
      setNotice({
        tone: 'success',
        title: 'Convert to PNG',
        message: result.message || `Converted ${result.converted || 0} file(s).`,
      })
      if (onReloadOverview) await onReloadOverview()
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Convert failed',
        message: err?.message || 'Could not convert to PNG.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handleWatchStart() {
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson('/api/logo-management/convert-png/watch', {
        watch_path: watchPath.trim(),
        remove_background: convertRemoveBg,
        delete_original: convertDeleteOriginal,
        scan_existing: true,
      })
      setWatchStatus(result)
      setNotice({
        tone: 'success',
        title: 'Convert watch',
        message: result.last_message || `Watching ${result.watch_path}`,
      })
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Watch failed',
        message: err?.message || 'Could not start convert watch.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handleWatchStop() {
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson('/api/logo-management/convert-png/watch/stop', {})
      setWatchStatus(result)
      setNotice({
        tone: 'success',
        title: 'Convert watch stopped',
        message: result.last_message || 'Watcher stopped.',
      })
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Stop watch failed',
        message: err?.message || 'Could not stop convert watch.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handleWatchScan() {
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson('/api/logo-management/convert-png/watch/scan', {})
      setWatchStatus(result)
      setNotice({
        tone: 'success',
        title: 'Watch scan',
        message: result.last_message || 'Queued existing files in watch folder.',
      })
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Watch scan failed',
        message: err?.message || 'Could not scan watch folder.',
      })
    } finally {
      setBusy(false)
    }
  }

  const summary = session?.summary || {}

  return (
    <div className="space-y-6">
      {notice ? <StatusBanner tone={notice.tone} message={`${notice.title}: ${notice.message}`} /> : null}

      <Panel
        title="Import Logos"
        subtitle="Scan → detect known assets → queue proposals → preview → apply. Organize ≠ assign to a team or league."
        action={
          <div className="flex flex-wrap gap-2">
            {job?.running ? (
              <ActionButton type="button" tone="danger" disabled={busy} onClick={handleCancel}>
                Cancel import
              </ActionButton>
            ) : (
              <ActionButton type="button" tone="accent" disabled={busy} onClick={handleScan}>
                {busy ? 'Starting…' : 'Scan & detect'}
              </ActionButton>
            )}
          </div>
        }
      >
        <div className="space-y-4 text-sm">
          <label className="flex items-start gap-3">
            <input
              type="checkbox"
              className={`${XL_CHECKBOX_CLASS} mt-0.5`}
              checked={useNewLibrary}
              onChange={(e) => setUseNewLibrary(e.target.checked)}
              disabled={job?.running || busy}
            />
            <span>
              Include configured new-library root
              {overview?.new_library_available ? (
                <>
                  : <code className="text-ink">{overview?.new_library_root}</code>
                </>
              ) : (
                <span className="text-ink-muted"> (not found — set OOTP_LOGO_LIBRARY_ROOT)</span>
              )}
            </span>
          </label>
          <div>
            <p className="mb-1 text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">
              Extra source folders / files (one per line)
            </p>
            <textarea
              className="min-h-[96px] w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-xs text-ink"
              value={sourcesText}
              onChange={(e) => setSourcesText(e.target.value)}
              placeholder="C:\path\to\extra\logos"
              disabled={job?.running || busy}
            />
          </div>
          <ul className="list-disc space-y-1 pl-5 text-ink-muted">
            <li>Already-known path/hash matches link to existing identities — no duplicate asset IDs.</li>
            <li>New files land as New / In Review — never silent Active.</li>
            <li>Uncertain names enter the Organize review queue.</li>
            <li>Physical copy into the managed library only after previewed apply.</li>
          </ul>
        </div>
      </Panel>

      <Panel title="Progress" subtitle="Interruptible / resumable like other Phase 3 jobs.">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Pending imports</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{overview?.pending_imports ?? 0}</p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Recently imported</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{overview?.recently_imported ?? 0}</p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">New this scan</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{summary.new_assets ?? job?.new_assets ?? 0}</p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Already known</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{summary.already_known ?? job?.already_known ?? 0}</p>
          </div>
        </div>
        {job?.running || job?.message ? (
          <div className="mt-4">
            <StatusBanner
              tone={job?.running ? 'warning' : 'success'}
              message={
                job?.running
                  ? `${job.phase || 'import'}: ${job.message || 'Working…'} (seen ${job.files_seen || 0})`
                  : job?.message || 'Idle'
              }
            />
          </div>
        ) : null}
        {session ? (
          <div className="mt-4 space-y-2 text-sm text-ink-muted">
            <p>
              Session <code className="text-ink">{session.session_id}</code> — {session.status}
            </p>
            <div className="flex flex-wrap gap-2">
              <PillBadge tone="warning" label="Protected hash matches" value={String(summary.protected_matches ?? 0)} />
              <PillBadge tone="success" label="Proposals" value={String(summary.proposals_created ?? 0)} />
              <PillBadge tone="warning" label="Uncertain queued" value={String(summary.uncertain_queued ?? 0)} />
              <PillBadge tone="danger" label="Errors" value={String(summary.errors ?? 0)} />
            </div>
            <p className="text-xs text-ink-faint">
              Import never assigns logos to entities. Review uncertain items in Organize Logos.
            </p>
          </div>
        ) : (
          <p className="mt-4 text-sm text-ink-muted">Run Scan &amp; detect to create an import session.</p>
        )}
      </Panel>

      <Panel
        title="Preview & apply"
        subtitle="Collision-safe copy into the managed new-library layout. Writes Operations history."
        action={
          <div className="flex flex-wrap gap-2">
            <ActionButton type="button" disabled={busy || !sessionId || job?.running} onClick={handlePreview}>
              Preview apply
            </ActionButton>
            <ActionButton
              type="button"
              tone="accent"
              disabled={
                busy ||
                !sessionId ||
                job?.running ||
                !preview ||
                preview.collision_count > 0 ||
                (preview.requires_confirm && !confirmLarge)
              }
              onClick={handleApply}
            >
              Apply import
            </ActionButton>
          </div>
        }
      >
        {preview ? (
          <div className="space-y-3 text-sm">
            <div className="flex flex-wrap gap-2">
              <PillBadge tone="default" label="Items" value={String(preview.total ?? 0)} />
              <PillBadge tone="accent" label="Copies" value={String(preview.copy_count ?? 0)} />
              <PillBadge tone="default" label="No-op / already in library" value={String(preview.noop_count ?? 0)} />
              <PillBadge tone="danger" label="Collisions" value={String(preview.collision_count ?? 0)} />
            </div>
            {preview.requires_confirm ? (
              <label className="flex items-start gap-3">
                <input
                  type="checkbox"
                  className={`${XL_CHECKBOX_CLASS} mt-0.5`}
                  checked={confirmLarge}
                  onChange={(e) => setConfirmLarge(e.target.checked)}
                />
                <span>
                  Confirm large batch ({preview.total} items ≥ {preview.large_batch_threshold}).
                </span>
              </label>
            ) : null}
            {preview.collision_count > 0 ? (
              <StatusBanner
                tone="warning"
                message="Unresolved destination collisions block apply. Resolve paths or exclude items first."
              />
            ) : null}
            {(preview.items || []).slice(0, 12).length ? (
              <ul className="divide-y divide-rule rounded border border-rule">
                {preview.items.slice(0, 12).map((item) => (
                  <li key={item.item_id} className="px-3 py-2">
                    <p className="font-medium text-ink">{item.target_filename || item.source_path}</p>
                    <p className="text-xs text-ink-faint">
                      {item.plan_status}: {item.plan_reason || item.detect_status}
                    </p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-ink-muted">No new items to apply in this session.</p>
            )}
          </div>
        ) : (
          <p className="text-sm text-ink-muted">
            After scan completes, preview the import plan before any files are copied.
          </p>
        )}
      </Panel>

      <Panel
        title="Convert to PNG"
        subtitle="Convert v2 — watch path, PSD/SVG(/HTML) loaders, rembg optional (off by default), delete-original only via audited Operations."
        action={
          <ActionButton type="button" size="xl" tone="accent" disabled={busy} onClick={handleConvertPng}>
            {busy ? 'Converting…' : 'Convert paths'}
          </ActionButton>
        }
      >
        <div className="space-y-3 text-sm">
          <p className="text-ink-muted">
            Point at folders like <code className="text-ink">zzz toBePNGed</code>, or PSD/SVG/SVGZ/HTML/jpg/webp
            paths. Large folders auto-split into ≤500-file chunks. Results land as PNG and write Operations
            history.
          </p>
          <textarea
            className="min-h-[72px] w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-xs text-ink"
            value={convertPaths}
            onChange={(e) => setConvertPaths(e.target.value)}
            placeholder="C:\path\to\file-or-folder"
            disabled={busy}
          />
          <label className="flex items-start gap-3">
            <input
              type="checkbox"
              className={`${XL_CHECKBOX_CLASS} mt-0.5`}
              checked={convertRemoveBg}
              onChange={(e) => setConvertRemoveBg(e.target.checked)}
              disabled={busy}
            />
            <span>
              Remove background (optional rembg; off by default)
              {convertCaps ? (
                <span className="text-ink-faint">
                  {' '}
                  — {convertCaps.rembg_available ? 'available' : 'not installed'}
                </span>
              ) : null}
            </span>
          </label>
          <label className="flex items-start gap-3">
            <input
              type="checkbox"
              className={`${XL_CHECKBOX_CLASS} mt-0.5`}
              checked={convertDeleteOriginal}
              onChange={(e) => setConvertDeleteOriginal(e.target.checked)}
              disabled={busy}
            />
            <span>
              Delete originals after convert
              <span className="text-ink-faint">
                {' '}
                — default off; when on, deletion is recorded in Operations (no silent deletes)
              </span>
            </span>
          </label>
          {convertCaps?.supported_extensions ? (
            <p className="text-xs text-ink-faint">
              Formats: {(convertCaps.supported_extensions || []).join(', ')}
            </p>
          ) : null}
          {convertCaps?.rembg_policy ? (
            <p className="text-xs text-ink-faint">{convertCaps.rembg_policy}</p>
          ) : null}

          <div className="border-t border-rule pt-3 space-y-3">
            <p className="font-medium text-ink">Folder watch</p>
            <p className="text-ink-muted">
              Watch a convert queue folder (png_service parity). New files are converted automatically;
              Operations history records each job.
            </p>
            <input
              type="text"
              className="w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-xs text-ink"
              value={watchPath}
              onChange={(e) => setWatchPath(e.target.value)}
              placeholder="C:\path\to\zzz toBePNGed"
              disabled={busy || watchStatus?.running}
            />
            <div className="flex flex-wrap gap-2">
              <ActionButton
                type="button"
                size="lg"
                tone="accent"
                disabled={busy || watchStatus?.running || !watchPath.trim()}
                onClick={handleWatchStart}
              >
                Start watch
              </ActionButton>
              <ActionButton
                type="button"
                size="lg"
                tone="default"
                disabled={busy || !watchStatus?.running}
                onClick={handleWatchStop}
              >
                Stop watch
              </ActionButton>
              <ActionButton
                type="button"
                size="lg"
                tone="default"
                disabled={busy || !watchStatus?.running}
                onClick={handleWatchScan}
              >
                Scan existing
              </ActionButton>
            </div>
            {watchStatus ? (
              <p className="text-xs text-ink-faint">
                {watchStatus.running ? 'Running' : 'Stopped'}
                {watchStatus.watch_path ? ` · ${watchStatus.watch_path}` : ''}
                {typeof watchStatus.pending === 'number' ? ` · pending ${watchStatus.pending}` : ''}
                {watchStatus.converting ? ` · converting ${watchStatus.converting}` : ''}
                {typeof watchStatus.converted_count === 'number'
                  ? ` · converted ${watchStatus.converted_count}`
                  : ''}
                {watchStatus.last_error ? ` · last error: ${watchStatus.last_error}` : ''}
              </p>
            ) : null}
          </div>

          {convertCaps?.ootp_tools_path ? (
            <p className="text-xs text-ink-faint">
              External tools path (reference): <code className="text-ink">{convertCaps.ootp_tools_path}</code>
            </p>
          ) : null}
        </div>
      </Panel>
    </div>
  )
}

function NamingRulesPanel() {
  const [payload, setPayload] = useState(null)
  const [draft, setDraft] = useState(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)

  const [sampleName, setSampleName] = useState('Copy of Sydney Blue Sox logo (1).png')
  const [location, setLocation] = useState('')
  const [nickname, setNickname] = useState('')
  const [abbrev, setAbbrev] = useState('')
  const [colorPrimary, setColorPrimary] = useState('')
  const [colorSecondary, setColorSecondary] = useState('')
  const [variant, setVariant] = useState('')
  const [preview, setPreview] = useState(null)
  const [previewBusy, setPreviewBusy] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await getJson('/api/logo-management/naming-rules')
      setPayload(data)
      setDraft({ ...data.rules })
    } catch (err) {
      setError(err)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    const handle = setTimeout(() => {
      load()
    }, 0)
    return () => clearTimeout(handle)
  }, [load])

  useEffect(() => {
    if (!draft) return undefined
    const handle = setTimeout(async () => {
      setPreviewBusy(true)
      try {
        const colors = [colorPrimary, colorSecondary].map((c) => c.trim()).filter(Boolean)
        const tokens = {}
        if (location.trim()) tokens.location = location.trim()
        if (nickname.trim()) tokens.nickname = nickname.trim()
        if (abbrev.trim()) tokens.abbrev = abbrev.trim()
        const result = await postJson('/api/logo-management/naming-rules/preview', {
          filename: sampleName,
          tokens: Object.keys(tokens).length ? tokens : null,
          colors: colors.length ? colors : null,
          variant: variant || null,
          rules: draft,
        })
        setPreview(result)
      } catch (err) {
        setPreview({ ok: false, error: err?.message || 'Preview failed' })
      } finally {
        setPreviewBusy(false)
      }
    }, 250)
    return () => clearTimeout(handle)
  }, [draft, sampleName, location, nickname, abbrev, colorPrimary, colorSecondary, variant])

  function patchDraft(key, value) {
    setDraft((prev) => (prev ? { ...prev, [key]: value } : prev))
  }

  async function handleSave() {
    setSaving(true)
    setNotice(null)
    try {
      const data = await putJson('/api/logo-management/naming-rules', { rules: draft })
      setPayload(data)
      setDraft({ ...data.rules })
      setNotice({ tone: 'success', title: 'Saved', message: 'Naming rules stored in metadata (no files renamed).' })
    } catch (err) {
      setNotice({ tone: 'error', title: 'Save failed', message: err?.message || 'Could not save rules.' })
    } finally {
      setSaving(false)
    }
  }

  async function handleReset() {
    setSaving(true)
    setNotice(null)
    try {
      const data = await postJson('/api/logo-management/naming-rules/reset')
      setPayload(data)
      setDraft({ ...data.rules })
      setNotice({ tone: 'success', title: 'Reset', message: 'Restored docs/logos.md defaults.' })
    } catch (err) {
      setNotice({ tone: 'error', title: 'Reset failed', message: err?.message || 'Could not reset.' })
    } finally {
      setSaving(false)
    }
  }

  if (loading && !draft) {
    return <LoadingState label="Loading Naming Rules…" />
  }
  if (error && !draft) {
    return <ErrorState error={error} onRetry={load} />
  }

  const variantOptions = payload?.variant_options || []
  const proposal = preview?.preview
  const collisions = preview?.collisions || []

  return (
    <div className="space-y-6">
      {notice ? <StatusBanner tone={notice.tone} message={`${notice.title}: ${notice.message}`} /> : null}

      <Panel
        title="Naming Rules"
        subtitle="Configurable standards compatible with docs/logos.md. Preview never writes or renames files."
        action={
          <div className="flex flex-wrap gap-2">
            <ActionButton type="button" disabled={saving || payload?.is_default} onClick={handleReset}>
              Reset to defaults
            </ActionButton>
            <ActionButton type="button" tone="accent" disabled={saving || !draft} onClick={handleSave}>
              {saving ? 'Saving…' : 'Save rules'}
            </ActionButton>
          </div>
        }
      >
        <p className="mb-4 text-sm text-ink-muted">{draft?.help}</p>
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          <label className="text-sm">
            <span className="mb-1 block text-ink-muted">Case policy</span>
            <select
              className="w-full rounded border border-rule bg-surface px-3 py-2 text-ink"
              value={draft?.case_policy || 'lowercase'}
              onChange={(event) => patchDraft('case_policy', event.target.value)}
            >
              <option value="lowercase">lowercase (docs/logos.md)</option>
              <option value="preserve">preserve</option>
              <option value="title">Title_Case tokens</option>
            </select>
          </label>
          <label className="text-sm">
            <span className="mb-1 block text-ink-muted">Separator</span>
            <select
              className="w-full rounded border border-rule bg-surface px-3 py-2 text-ink"
              value={draft?.separator || '_'}
              onChange={(event) => patchDraft('separator', event.target.value)}
            >
              <option value="_">underscore (_)</option>
            </select>
          </label>
          <label className="flex items-center gap-3 text-sm">
            <input
              type="checkbox"
              className={XL_CHECKBOX_CLASS}
              checked={Boolean(draft?.strip_copy_markers)}
              onChange={(event) => patchDraft('strip_copy_markers', event.target.checked)}
            />
            <span className="text-ink-muted">Strip copy markers ((1), Copy of, …)</span>
          </label>
          <label className="flex items-center gap-3 text-sm">
            <input
              type="checkbox"
              className={XL_CHECKBOX_CLASS}
              checked={Boolean(draft?.strip_era_markers)}
              onChange={(event) => patchDraft('strip_era_markers', event.target.checked)}
            />
            <span className="text-ink-muted">Strip trailing era years</span>
          </label>
          <label className="flex items-center gap-3 text-sm">
            <input
              type="checkbox"
              className={XL_CHECKBOX_CLASS}
              checked={Boolean(draft?.include_color_tokens)}
              onChange={(event) => patchDraft('include_color_tokens', event.target.checked)}
            />
            <span className="text-ink-muted">Include hex color tokens on main</span>
          </label>
          <label className="flex items-center gap-3 text-sm">
            <input
              type="checkbox"
              className={XL_CHECKBOX_CLASS}
              checked={Boolean(draft?.lowercase_hex)}
              onChange={(event) => patchDraft('lowercase_hex', event.target.checked)}
            />
            <span className="text-ink-muted">Lowercase hex (0e2443)</span>
          </label>
          <label className="flex items-center gap-3 text-sm">
            <input
              type="checkbox"
              className={XL_CHECKBOX_CLASS}
              checked={Boolean(draft?.normalize_variant_aliases)}
              onChange={(event) => patchDraft('normalize_variant_aliases', event.target.checked)}
            />
            <span className="text-ink-muted">Normalize aliases (_wm→_wordmark, _tb→_throwback)</span>
          </label>
          <label className="flex items-center gap-3 text-sm">
            <input
              type="checkbox"
              className={XL_CHECKBOX_CLASS}
              checked={Boolean(draft?.preserve_extension)}
              onChange={(event) => patchDraft('preserve_extension', event.target.checked)}
            />
            <span className="text-ink-muted">Preserve original extension</span>
          </label>
        </div>
        <p className="mt-4 text-xs text-ink-faint">
          Rules never invent team location or nickname solely to clean a name. Disk apply is Phase 3.
          {payload?.is_default ? ' Currently using defaults.' : ' Custom rules saved.'}
        </p>
      </Panel>

      <Panel title="Live filename preview" subtitle="Sample input or paste a messy name — proposed output updates as you edit rules.">
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="space-y-3">
            <label className="block text-sm">
              <span className="mb-1 block text-ink-muted">Current filename</span>
              <input
                className="w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-sm text-ink"
                value={sampleName}
                onChange={(event) => setSampleName(event.target.value)}
              />
            </label>
            <div className="grid gap-3 sm:grid-cols-3">
              <label className="text-sm">
                <span className="mb-1 block text-ink-muted">Location (optional)</span>
                <input
                  className="w-full rounded border border-rule bg-surface px-3 py-2 text-ink"
                  value={location}
                  onChange={(event) => setLocation(event.target.value)}
                  placeholder="leave blank — no invent"
                />
              </label>
              <label className="text-sm">
                <span className="mb-1 block text-ink-muted">Nickname (optional)</span>
                <input
                  className="w-full rounded border border-rule bg-surface px-3 py-2 text-ink"
                  value={nickname}
                  onChange={(event) => setNickname(event.target.value)}
                />
              </label>
              <label className="text-sm">
                <span className="mb-1 block text-ink-muted">Abbrev (optional)</span>
                <input
                  className="w-full rounded border border-rule bg-surface px-3 py-2 text-ink"
                  value={abbrev}
                  onChange={(event) => setAbbrev(event.target.value)}
                />
              </label>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              <label className="text-sm">
                <span className="mb-1 block text-ink-muted">Primary hex</span>
                <input
                  className="w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-ink"
                  value={colorPrimary}
                  onChange={(event) => setColorPrimary(event.target.value)}
                  placeholder="0e2443"
                />
              </label>
              <label className="text-sm">
                <span className="mb-1 block text-ink-muted">Secondary hex</span>
                <input
                  className="w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-ink"
                  value={colorSecondary}
                  onChange={(event) => setColorSecondary(event.target.value)}
                  placeholder="5cb1e3"
                />
              </label>
              <label className="text-sm">
                <span className="mb-1 block text-ink-muted">Variant</span>
                <select
                  className="w-full rounded border border-rule bg-surface px-3 py-2 text-ink"
                  value={variant}
                  onChange={(event) => setVariant(event.target.value)}
                >
                  <option value="">main (or detect)</option>
                  {variantOptions.map((opt) => (
                    <option key={opt} value={opt}>
                      _{opt}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>

          <div className="rounded border border-rule bg-surface/60 p-4">
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">
              {previewBusy ? 'Updating…' : 'Proposed name'}
            </p>
            <p className="mt-2 break-all font-mono text-lg font-semibold text-ink">
              {proposal?.proposed_filename || '—'}
            </p>
            {proposal?.changed === false ? (
              <p className="mt-2 text-xs text-ink-faint">Already matches current rules.</p>
            ) : null}
            {proposal?.warnings?.length ? (
              <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-ink-muted">
                {proposal.warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            ) : null}
            {preview?.collision ? (
              <div className="mt-4">
                <StatusBanner
                  tone="warning"
                  message={`Collision: ${collisions.length} indexed asset(s) already use this filename.`}
                />
                <ul className="mt-2 space-y-1 text-xs text-ink-muted">
                  {collisions.slice(0, 5).map((row) => (
                    <li key={row.asset_id} className="break-all">
                      {row.filename} · {row.status} · {row.repository}
                    </li>
                  ))}
                </ul>
              </div>
            ) : preview?.ok ? (
              <p className="mt-4 text-xs text-ink-faint">No indexed filename collision.</p>
            ) : null}
            <p className="mt-4 text-xs text-ink-faint">writes_disk: false — preview only.</p>
          </div>
        </div>
      </Panel>
    </div>
  )
}

/** SIM-540 / SIM-564 — Organize speed-review shortcuts. Group cards decide the whole variant group. */
const ORGANIZE_SHORTCUT_HELP =
  'A approve · R reject · D defer · S skip · T take suggested name · J/K or ↑/↓ move · ? toggle legend. On a variant group, A/R/D act on every remaining member. Group approve applies as one Operations batch. Single-logo Apply ready still requires preview confirm.'

function organizeCardsFromPayload(result) {
  if (Array.isArray(result?.cards) && result.cards.length) return result.cards
  return (result?.items || []).map((row) => ({
    card_id: row.proposal_id,
    kind: 'single',
    group_id: row.group_id || null,
    member_count: row.member_count || 1,
    member_ids: row.member_ids || [row.proposal_id],
    member_asset_ids: row.member_asset_ids || [row.asset_id],
    representative: row,
    members: [
      {
        proposal_id: row.proposal_id,
        asset_id: row.asset_id,
        current_filename: row.current_filename,
        proposed_filename: row.proposed_filename,
        has_thumbnail: Boolean(row.asset?.has_thumbnail),
      },
    ],
    folders_disagree: false,
    requires_edit: false,
    proposed_filename: row.proposed_filename,
    proposed_category_ids: row.proposed_category_ids || [],
    status: row.status,
    collision: Boolean(row.collision),
  }))
}

function organizeCardKey(row) {
  if (!row) return ''
  if (row.kind === 'group' && row.group_id) return `group:${row.group_id}`
  return row.proposal_id || ''
}

function suggestedFilenameForProposal(row) {
  if (!row) return ''
  const stem = String(row.assist?.suggested_name || '').trim()
  if (stem) {
    if (stem.includes('.')) return stem
    const fromProposed = String(row.proposed_filename || '')
    const fromCurrent = String(row.current_filename || '')
    const extMatch = (fromProposed || fromCurrent).match(/(\.[^.]+)$/)
    return `${stem}${extMatch ? extMatch[1] : '.png'}`
  }
  return row.proposed_filename || ''
}

function OrganizePanel() {
  const [status, setStatus] = useState('pending_review')
  const [q, setQ] = useState('')
  const [collisionOnly, setCollisionOnly] = useState(false)
  const [sort, setSort] = useState('updated_desc')
  const [offset, setOffset] = useState(0)
  const [data, setData] = useState(null)
  const [categories, setCategories] = useState([])
  const [selectedId, setSelectedId] = useState(null)
  const [selectedIds, setSelectedIds] = useState(() => new Set())
  const [draftName, setDraftName] = useState('')
  const [draftCats, setDraftCats] = useState([])
  const [draftNote, setDraftNote] = useState('')
  const [catFilter, setCatFilter] = useState('')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [showShortcutLegend, setShowShortcutLegend] = useState(true)
  const { requestConfirm, confirmDialog } = useConfirmDialog()
  const limit = 40

  const queryPath = useMemo(() => {
    const params = new URLSearchParams()
    if (status) params.set('status', status)
    if (q.trim()) params.set('q', q.trim())
    if (collisionOnly) params.set('collision', 'true')
    params.set('sort', sort)
    params.set('limit', String(limit))
    params.set('offset', String(offset))
    params.set('grouped', 'true')
    return `/api/logo-management/proposals?${params.toString()}`
  }, [status, q, collisionOnly, sort, offset])

  const load = useCallback(async (preferredId = null) => {
    setLoading(true)
    setError(null)
    try {
      const result = await getJson(queryPath)
      setData(result)
      const nextCards = organizeCardsFromPayload(result)
      setSelectedId((current) => {
        if (!nextCards.length) return null
        const want = preferredId || current
        const still = nextCards.find((card) => card.card_id === want)
        const next = still || nextCards[0]
        const row = next.representative || {}
        setDraftName(next.proposed_filename || row.proposed_filename || '')
        setDraftCats(next.proposed_category_ids || row.proposed_category_ids || [])
        setDraftNote(row.reviewer_note || '')
        return next.card_id
      })
    } catch (err) {
      setError(err)
    } finally {
      setLoading(false)
    }
  }, [queryPath])

  useEffect(() => {
    getJson('/api/logo-management/categories')
      .then((payload) => setCategories(payload.items || payload.categories || []))
      .catch(() => setCategories([]))
  }, [])

  useEffect(() => {
    const handle = setTimeout(() => {
      load()
    }, 200)
    return () => clearTimeout(handle)
  }, [load])

  const organizeFilterKey = `${status}|${q}|${collisionOnly}|${sort}`
  const [seenOrganizeFilterKey, setSeenOrganizeFilterKey] = useState(organizeFilterKey)
  if (seenOrganizeFilterKey !== organizeFilterKey) {
    setSeenOrganizeFilterKey(organizeFilterKey)
    setOffset(0)
    setSelectedIds(new Set())
  }

  const items = data?.items || []
  const cards = organizeCardsFromPayload(data)
  const total = data?.card_total ?? data?.total ?? 0
  const counts = data?.counts || {}
  const selectedCard = cards.find((card) => card.card_id === selectedId) || null
  const selected = selectedCard?.representative || null
  const selectedIsGroup = selectedCard?.kind === 'variant_group'
  const filteredCategories = useMemo(() => {
    const needle = catFilter.trim().toLowerCase()
    const selectedFirst = [...categories].sort((a, b) => {
      const aOn = draftCats.includes(a.category_id) ? 0 : 1
      const bOn = draftCats.includes(b.category_id) ? 0 : 1
      if (aOn !== bOn) return aOn - bOn
      return String(a.name).localeCompare(String(b.name), undefined, { sensitivity: 'base' })
    })
    if (!needle) return selectedFirst
    return selectedFirst.filter((cat) => {
      const hay = `${cat.name} ${FAMILY_LABELS[cat.family] || cat.family}`.toLowerCase()
      return hay.includes(needle)
    })
  }, [categories, catFilter, draftCats])

  function selectRow(card) {
    const row = card.representative || card
    setSelectedId(card.card_id || row.proposal_id)
    setDraftName(card.proposed_filename || row.proposed_filename || '')
    setDraftCats(card.proposed_category_ids || row.proposed_category_ids || [])
    setDraftNote(row.reviewer_note || '')
  }

  function toggleSelect(proposalId) {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(proposalId)) next.delete(proposalId)
      else next.add(proposalId)
      return next
    })
  }

  function toggleCat(categoryId) {
    setDraftCats((prev) =>
      prev.includes(categoryId) ? prev.filter((id) => id !== categoryId) : [...prev, categoryId],
    )
  }

  async function saveEdits() {
    if (!selected) return
    setBusy(true)
    setNotice(null)
    try {
      if (selectedIsGroup && selectedCard?.group_id) {
        const updated = await patchJson(`/api/logo-management/proposals/groups/${selectedCard.group_id}`, {
          proposed_filename: draftName,
          proposed_category_ids: draftCats,
          reviewer_note: draftNote,
        })
        setNotice({
          tone: 'success',
          title: 'Saved',
          message: `Same folders applied to ${updated.updated || selectedCard.member_count} variants. Names kept per-member suffixes.`,
        })
        await load(selectedCard.group_id)
        return
      }
      const updated = await patchJson(`/api/logo-management/proposals/${selected.proposal_id}`, {
        proposed_filename: draftName,
        proposed_category_ids: draftCats,
        reviewer_note: draftNote,
      })
      setNotice({ tone: 'success', title: 'Saved', message: 'Proposal edited (metadata only — no disk write).' })
      await load()
      setSelectedId(updated.proposal_id)
      setDraftName(updated.proposed_filename || '')
      setDraftCats(updated.proposed_category_ids || [])
      setDraftNote(updated.reviewer_note || '')
    } catch (err) {
      setNotice({ tone: 'error', title: 'Save failed', message: err?.message || 'Could not save.' })
    } finally {
      setBusy(false)
    }
  }

  async function decideOne(action) {
    if (!selected || !selectedCard) return
    if (action === 'approve' && selectedCard.requires_edit) {
      setNotice({
        tone: 'warning',
        title: 'Edit required',
        message: 'Members already disagree on folders — save an edit before approve.',
      })
      return
    }
    const idx = cards.findIndex((card) => card.card_id === selectedCard.card_id)
    const advanceTo = (idx >= 0 ? cards[idx + 1] || cards[idx - 1] : null)?.card_id || null
    setBusy(true)
    setNotice(null)
    try {
      if (selectedIsGroup && selectedCard.group_id) {
        const dirty =
          draftName !== (selectedCard.proposed_filename || selected.proposed_filename) ||
          JSON.stringify(draftCats) !== JSON.stringify(selectedCard.proposed_category_ids || selected.proposed_category_ids || []) ||
          draftNote !== (selected.reviewer_note || '')
        const result = await postJson(`/api/logo-management/proposals/groups/${selectedCard.group_id}/decide`, {
          action,
          reviewer_note: draftNote || null,
          proposed_filename: dirty || action === 'approve' ? draftName : null,
          proposed_category_ids: dirty || action === 'approve' ? draftCats : null,
        })
        const labels = {
          approve: result.message || 'Group applied as one Operations batch.',
          reject: 'Rejected every remaining variant.',
          defer: 'Deferred every remaining variant.',
        }
        setNotice({ tone: 'success', title: action, message: labels[action] || 'Done.' })
        setSelectedIds((prev) => {
          const next = new Set(prev)
          for (const id of selectedCard.member_ids || []) next.delete(id)
          return next
        })
        await load(advanceTo)
        return
      }
      if (
        draftName !== selected.proposed_filename ||
        JSON.stringify(draftCats) !== JSON.stringify(selected.proposed_category_ids || []) ||
        draftNote !== (selected.reviewer_note || '')
      ) {
        await patchJson(`/api/logo-management/proposals/${selected.proposal_id}`, {
          proposed_filename: draftName,
          proposed_category_ids: draftCats,
          reviewer_note: draftNote,
        })
      }
      await postJson(`/api/logo-management/proposals/${selected.proposal_id}/decide`, {
        action,
        reviewer_note: draftNote || null,
      })
      const labels = {
        approve: 'Queued as ready_to_apply (Phase 3 apply — no disk change yet).',
        reject: 'Marked rejected.',
        defer: 'Deferred for later review.',
      }
      setNotice({ tone: 'success', title: action, message: labels[action] || 'Done.' })
      setSelectedIds((prev) => {
        const next = new Set(prev)
        next.delete(selected.proposal_id)
        return next
      })
      await load(advanceTo)
    } catch (err) {
      const detail = err?.detail
      const msg =
        (typeof detail === 'object' && (detail?.error || detail?.message)) ||
        (typeof detail === 'string' ? detail : null) ||
        err?.message ||
        'Decision failed.'
      setNotice({ tone: 'error', title: 'Blocked', message: String(msg) })
      await load()
    } finally {
      setBusy(false)
    }
  }

  async function splitMember(member) {
    if (!selectedCard?.group_id || !member?.asset_id) return
    setBusy(true)
    setNotice(null)
    try {
      await postJson(`/api/logo-management/proposals/groups/${selectedCard.group_id}/split`, {
        asset_id: member.asset_id,
        proposal_id: member.proposal_id,
      })
      setNotice({
        tone: 'success',
        title: 'Split',
        message: `${member.current_filename || 'Member'} queued alone for review.`,
      })
      await load(member.proposal_id)
    } catch (err) {
      setNotice({ tone: 'error', title: 'Split failed', message: err?.message || 'Could not split member.' })
    } finally {
      setBusy(false)
    }
  }

  function takeSuggestedName() {
    if (!selected) return
    const suggested = suggestedFilenameForProposal(selected)
    if (!suggested) {
      setNotice({
        tone: 'warning',
        title: 'No suggestion',
        message: 'No assist/proposed filename to take for this row.',
      })
      return
    }
    if (draftName === suggested) {
      setNotice({
        tone: 'default',
        title: 'Already set',
        message: `Draft already uses ${suggested}.`,
      })
      return
    }
    setDraftName(suggested)
    setNotice({
      tone: 'success',
      title: 'Took suggestion',
      message: `Draft filename → ${suggested} (not saved until Save edits or Approve).`,
    })
  }

  function skipCurrent() {
    if (!selectedCard) return
    const idx = cards.findIndex((card) => card.card_id === selectedCard.card_id)
    if (idx >= 0 && idx < cards.length - 1) {
      selectRow(cards[idx + 1])
      return
    }
    setNotice({
      tone: 'default',
      title: 'End of page',
      message: 'No next row on this page — use Next page or change filters.',
    })
  }

  async function decideBatch(action) {
    const ids = [...selectedIds]
    if (!ids.length) {
      setNotice({ tone: 'warning', title: 'Nothing selected', message: 'Select rows with the checkboxes first.' })
      return
    }
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson('/api/logo-management/proposals/batch-decide', {
        proposal_ids: ids,
        action,
        reviewer_note: draftNote || null,
      })
      if (action === 'approve' && result.blocked_collisions > 0) {
        setNotice({
          tone: 'warning',
          title: 'Partial batch',
          message:
            result.message ||
            `Approved ${result.approved}; blocked ${result.blocked_collisions} collision(s). Resolve names, then retry.`,
        })
      } else {
        setNotice({
          tone: 'success',
          title: 'Batch complete',
          message: `${action}: ${result.approved + result.rejected + result.deferred} updated. No disk writes.`,
        })
      }
      setSelectedIds(new Set())
      await load()
    } catch (err) {
      setNotice({ tone: 'error', title: 'Batch failed', message: err?.message || 'Could not update.' })
    } finally {
      setBusy(false)
    }
  }

  async function seedQueue() {
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson('/api/logo-management/proposals/seed', {
        repository: 'new',
        asset_status: 'New',
        limit: 200,
      })
      setNotice({
        tone: 'success',
        title: 'Queue seeded',
        message: `Created ${result.created}, refreshed ${result.refreshed} (Naming Rules preview only).`,
      })
      setStatus('pending_review')
      setOffset(0)
      await load()
    } catch (err) {
      setNotice({ tone: 'error', title: 'Seed failed', message: err?.message || 'Could not seed.' })
    } finally {
      setBusy(false)
    }
  }

  async function previewAndApplyReady() {
    setBusy(true)
    setNotice(null)
    try {
      const ids = selectedIds.size ? [...selectedIds] : undefined
      const preview = await postJson('/api/logo-management/apply/preview', {
        proposal_ids: ids || null,
      })
      if (!preview.applyable) {
        setNotice({
          tone: 'warning',
          title: 'Nothing to apply',
          message:
            preview.block_reason ||
            `Blocked ${preview.blocked_collisions}, skipped ${preview.skipped}, failed ${preview.failed}.`,
        })
        return
      }
      const collisionNote =
        preview.blocked_collisions > 0
          ? ` ${preview.blocked_collisions} collision(s) stay ready_to_apply (no overwrite).`
          : ''
      const largeNote = preview.requires_large_confirm
        ? ` Large batch (≥${preview.large_batch_threshold}) — confirm to proceed.`
        : ''
      const ok = await requestConfirm({
        title: 'Apply proposals?',
        message:
          `Apply ${preview.applyable} ready proposal(s)?${collisionNote}${largeNote}\n\n` +
          'This renames/moves files on disk and updates metadata. Active/Historical stay protected.',
      })
      if (!ok) {
        setNotice({ tone: 'default', title: 'Cancelled', message: 'Apply not started.' })
        return
      }
      const result = await postJson('/api/logo-management/apply', {
        proposal_ids: ids || null,
        confirm_large: Boolean(preview.requires_large_confirm),
      })
      setNotice({
        tone: 'success',
        title: 'Apply started',
        message: result.message || 'Background apply job running. Check Operations for history.',
      })
      setStatus('ready_to_apply')
      await load()
    } catch (err) {
      const detail = err?.detail
      const msg =
        (typeof detail === 'object' && detail?.error) ||
        err?.message ||
        'Apply failed to start.'
      setNotice({ tone: 'error', title: 'Apply blocked', message: String(msg) })
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    function onKey(event) {
      if (busy) return
      if (event.metaKey || event.ctrlKey || event.altKey) return
      const tag = event.target?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || event.target?.isContentEditable) {
        return
      }
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key
      if (key === '?' || (event.shiftKey && key === '/')) {
        event.preventDefault()
        setShowShortcutLegend((open) => !open)
        return
      }
      if (!selectedCard) return
      const idx = cards.findIndex((card) => card.card_id === selectedCard.card_id)
      if (key === 'j' || key === 'ArrowDown') {
        event.preventDefault()
        if (idx >= 0 && idx < cards.length - 1) selectRow(cards[idx + 1])
        return
      }
      if (key === 'k' || key === 'ArrowUp') {
        event.preventDefault()
        if (idx > 0) selectRow(cards[idx - 1])
        return
      }
      if (key === 's') {
        event.preventDefault()
        skipCurrent()
        return
      }
      if (key === 't') {
        event.preventDefault()
        takeSuggestedName()
        return
      }
      if (key === 'a') {
        event.preventDefault()
        void decideOne('approve')
        return
      }
      if (key === 'r') {
        event.preventDefault()
        void decideOne('reject')
        return
      }
      if (key === 'd') {
        event.preventDefault()
        void decideOne('defer')
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selected, selectedCard, busy, cards, draftName, draftCats, draftNote])

  return (
    <div className="space-y-4">
      {notice ? <StatusBanner tone={notice.tone} message={`${notice.title}: ${notice.message}`} /> : null}

      <Panel
        title="Organize Logos"
        subtitle="Human review of proposed names and categories. Approve queues ready_to_apply — Apply/execute is Phase 3 Operations."
        action={
          <div className="flex w-full flex-col gap-3 sm:flex-row sm:flex-wrap">
            <ActionButton type="button" size="xl" disabled={busy} onClick={seedQueue}>
              {busy ? 'Working…' : 'Seed from Naming Rules'}
            </ActionButton>
            <ActionButton type="button" size="xl" tone="accent" disabled={busy} onClick={previewAndApplyReady}>
              Apply ready
            </ActionButton>
          </div>
        }
      >
        <StatusBanner
          tone="warning"
          message="Active/Historical stay protected. Approve queues ready_to_apply; Apply ready runs Phase 3 rename/move with collision detection (no silent overwrite)."
        />
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-ink-muted">
          <span className="font-semibold uppercase tracking-[0.14em] text-ink-faint">Speed review</span>
          <HelpTip
            label="Organize keyboard shortcuts"
            content={ORGANIZE_SHORTCUT_HELP}
          />
          <button
            type="button"
            className="rounded border border-rule px-2 py-0.5 text-ink-muted hover:border-link hover:text-link"
            onClick={() => setShowShortcutLegend((open) => !open)}
            aria-expanded={showShortcutLegend}
          >
            {showShortcutLegend ? 'Hide shortcuts' : 'Show shortcuts'} (?)
          </button>
        </div>
        {showShortcutLegend ? (
          <p className="mt-2 rounded border border-rule bg-surface/60 px-3 py-2 text-xs text-ink-muted">
            <span className="font-semibold text-ink">Shortcuts:</span>{' '}
            <kbd className="rounded border border-rule px-1">A</kbd> Approve ·{' '}
            <kbd className="rounded border border-rule px-1">R</kbd> Reject ·{' '}
            <kbd className="rounded border border-rule px-1">D</kbd> Defer ·{' '}
            <kbd className="rounded border border-rule px-1">S</kbd> Skip ·{' '}
            <kbd className="rounded border border-rule px-1">T</kbd> Take suggested name ·{' '}
            <kbd className="rounded border border-rule px-1">J</kbd>/<kbd className="rounded border border-rule px-1">K</kbd>{' '}
            or ↑/↓ move. Variant groups share one A/R/D. Group approve applies as one Operations batch. Single logos still use Apply ready (preview confirm).
          </p>
        ) : null}
        <div className="mt-4 flex flex-wrap gap-2">
          <PillBadge tone="warning" label="Pending review" value={String(counts.pending_review ?? 0)} />
          <PillBadge tone="success" label="Ready to apply" value={String(counts.ready_to_apply ?? 0)} />
          <PillBadge tone="danger" label="Rejected" value={String(counts.rejected ?? 0)} />
          <PillBadge tone="default" label="Deferred" value={String(counts.deferred ?? 0)} />
          <PillBadge
            tone="accent"
            label="Learned"
            value={`Learned from ${data?.learned_session_count ?? 0} decisions this session.`}
          />
        </div>
        <div className="mt-4 flex flex-col gap-3 lg:flex-row lg:items-end">
          <label className="text-sm">
            <span className="mb-1 block text-ink-muted">Queue</span>
            <select
              className="rounded border border-rule bg-surface px-3 py-2 text-ink"
              value={status}
              onChange={(event) => setStatus(event.target.value)}
            >
              <option value="pending_review">Pending + uncertain</option>
              <option value="pending">Pending</option>
              <option value="uncertain">Uncertain</option>
              <option value="ready_to_apply">Ready to apply</option>
              <option value="applied">Applied</option>
              <option value="failed">Failed</option>
              <option value="skipped">Skipped</option>
              <option value="rejected">Rejected</option>
              <option value="deferred">Deferred</option>
              <option value="">All</option>
            </select>
          </label>
          <label className="flex-1 text-sm">
            <span className="mb-1 block text-ink-muted">Search</span>
            <input
              className="w-full rounded border border-rule bg-surface px-3 py-2 text-ink"
              value={q}
              onChange={(event) => setQ(event.target.value)}
              placeholder="Current or proposed filename"
            />
          </label>
          <label className="text-sm">
            <span className="mb-1 block text-ink-muted">Sort</span>
            <select
              className="rounded border border-rule bg-surface px-3 py-2 text-ink"
              value={sort}
              onChange={(event) => setSort(event.target.value)}
            >
              <option value="updated_desc">Updated (newest)</option>
              <option value="filename_asc">Proposed name A–Z</option>
              <option value="current_asc">Current name A–Z</option>
            </select>
          </label>
          <label className="flex items-center gap-3 text-sm text-ink-muted">
            <input
              type="checkbox"
              className={XL_CHECKBOX_CLASS}
              checked={collisionOnly}
              onChange={(event) => setCollisionOnly(event.target.checked)}
            />
            Collisions only
          </label>
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <ActionButton
            type="button"
            size="xl"
            tone="accent"
            disabled={busy || !selectedIds.size}
            onClick={() => decideBatch('approve')}
          >
            Approve selected
          </ActionButton>
          <ActionButton type="button" size="xl" disabled={busy || !selectedIds.size} onClick={() => decideBatch('reject')}>
            Reject selected
          </ActionButton>
          <ActionButton type="button" size="xl" disabled={busy || !selectedIds.size} onClick={() => decideBatch('defer')}>
            Defer selected
          </ActionButton>
          <span className="self-center text-xs text-ink-faint">
            {selectedIds.size} selected · A/R/D decide · S skip · T suggestion · J/K move
          </span>
        </div>
        <p className="mt-2 text-xs text-ink-faint">
          {loading ? 'Loading…' : `${total.toLocaleString()} review cards in this filter`}
        </p>
        {error ? <ErrorState error={error} onRetry={load} /> : null}
      </Panel>

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="max-h-[70vh] overflow-auto rounded border border-rule">
          <table className="min-w-full text-left text-sm">
            <thead className="sticky top-0 bg-surface text-xs uppercase tracking-wide text-ink-faint">
              <tr>
                <th className="px-2 py-2"> </th>
                <th className="px-2 py-2">Thumb</th>
                <th className="px-2 py-2">Current</th>
                <th className="px-2 py-2">Proposed</th>
                <th className="px-2 py-2">Status</th>
                <th className="px-2 py-2">Flags</th>
              </tr>
            </thead>
            <tbody>
              {cards.map((card) => {
                const row = card.representative || {}
                const asset = row.asset || {}
                const memberIds = card.member_ids || [row.proposal_id]
                const allChecked = memberIds.every((id) => selectedIds.has(id))
                return (
                  <tr
                    key={card.card_id}
                    className={`cursor-pointer border-t border-rule ${
                      selectedId === card.card_id ? 'bg-surface' : 'hover:bg-surface/70'
                    }`}
                    onClick={() => selectRow(card)}
                  >
                    <td className="px-2 py-2" onClick={(event) => event.stopPropagation()}>
                      <input
                        type="checkbox"
                        className={XL_CHECKBOX_CLASS}
                        checked={allChecked}
                        onChange={() => {
                          setSelectedIds((prev) => {
                            const next = new Set(prev)
                            if (allChecked) memberIds.forEach((id) => next.delete(id))
                            else memberIds.forEach((id) => next.add(id))
                            return next
                          })
                        }}
                      />
                    </td>
                    <td className="px-2 py-2">
                      <div className="flex items-center gap-1">
                        <div className="logo-thumb-checker flex h-12 w-12 items-center justify-center">
                          {asset.has_thumbnail ? (
                            <img
                              src={thumbUrl(row.asset_id)}
                              alt=""
                              className="max-h-full max-w-full object-contain"
                              loading="lazy"
                            />
                          ) : (
                            <span className="text-[10px] text-ink-faint">—</span>
                          )}
                        </div>
                        {card.kind === 'variant_group' ? (
                          <div className="flex max-w-[7rem] flex-wrap gap-0.5">
                            {(card.members || []).slice(0, 4).map((member) => (
                              <div
                                key={member.asset_id}
                                className="logo-thumb-checker flex h-6 w-6 items-center justify-center rounded border border-rule"
                                title={member.current_filename}
                              >
                                {member.has_thumbnail ? (
                                  <img
                                    src={thumbUrl(member.asset_id)}
                                    alt=""
                                    className="max-h-full max-w-full object-contain"
                                    loading="lazy"
                                  />
                                ) : null}
                              </div>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    </td>
                    <td className="max-w-[10rem] truncate px-2 py-2 font-mono text-xs" title={row.current_filename}>
                      {row.current_filename}
                      {card.kind === 'variant_group' ? (
                        <span className="mt-0.5 block text-[10px] text-ink-faint">
                          {card.count_label || `${card.member_count} variants`}
                        </span>
                      ) : null}
                    </td>
                    <td className="max-w-[10rem] truncate px-2 py-2 font-mono text-xs" title={row.proposed_filename}>
                      {row.proposed_filename}
                    </td>
                    <td className="px-2 py-2">
                      <PillBadge
                        tone={PROPOSAL_STATUS_TONES[row.status] || 'default'}
                        value={row.status}
                      />
                    </td>
                    <td className="px-2 py-2 text-xs text-ink-muted">
                      {card.kind === 'variant_group' ? (
                        <span className="mr-1 text-accent">{card.member_count} variants</span>
                      ) : null}
                      {card.folders_disagree ? <span className="text-warning">folders differ</span> : null}
                      {card.requires_edit ? <span className="ml-1 text-warning">edit required</span> : null}
                      {row.collision || card.collision ? <span className="text-danger">collision</span> : null}
                      {row.uncertain && !row.collision ? 'uncertain' : null}
                      {asset.protected ? (
                        <span className="ml-1 text-accent">protected</span>
                      ) : null}
                    </td>
                  </tr>
                )
              })}
              {!cards.length && !loading ? (
                <tr>
                  <td colSpan={6} className="px-3 py-8 text-center text-sm text-ink-muted">
                    No proposals in this filter. Seed from Naming Rules or run proposal generation (SIM-397).
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
          <div className="flex items-center justify-between border-t border-rule px-3 py-2">
            <ActionButton
              type="button"
              disabled={offset <= 0 || loading}
              onClick={() => setOffset((value) => Math.max(0, value - limit))}
            >
              Previous
            </ActionButton>
            <span className="text-xs text-ink-faint">
              {total === 0 ? '0' : `${offset + 1}–${Math.min(offset + limit, total)}`} of {total}
            </span>
            <ActionButton
              type="button"
              disabled={offset + limit >= total || loading}
              onClick={() => setOffset((value) => value + limit)}
            >
              Next
            </ActionButton>
          </div>
        </div>

        <Panel title="Review" subtitle="Edit name/categories, then approve, reject, or defer. Keyboard: A/R/D/S/T.">
          {selected ? (
            <div className="space-y-3 text-sm">
              <div className="logo-thumb-checker flex aspect-square max-h-40 items-center justify-center rounded border border-rule">
                {selected.asset?.has_thumbnail ? (
                  <img
                    src={thumbUrl(selected.asset_id)}
                    alt={selected.current_filename}
                    className="max-h-full max-w-full object-contain"
                  />
                ) : (
                  <span className="text-ink-faint">No thumbnail</span>
                )}
              </div>
              {selected.asset?.protected ? (
                <StatusBanner
                  tone="accent"
                  message={`${selected.asset.status} asset — protected. Approve only queues metadata for Phase 3; path and entity assignments stay unchanged.`}
                />
              ) : null}
              {selected.collision ? (
                <StatusBanner
                  tone="warning"
                  message="Unresolved filename collision — edit the proposed name before approve. Batch approve skips conflicting rows."
                />
              ) : null}
              {selectedIsGroup ? (
                <div className="space-y-2 rounded border border-rule p-3">
                  <p className="text-xs font-semibold uppercase tracking-wide text-ink-faint">
                    {selectedCard.count_label || `${selectedCard.member_count} variants`}
                  </p>
                  {selectedCard.folders_disagree ? (
                    <StatusBanner
                      tone="warning"
                      message="Members already sit in different folders. Save an edit before one-click approve."
                    />
                  ) : null}
                  <div className="flex flex-wrap gap-2">
                    {(selectedCard.members || []).map((member) => (
                      <figure key={member.asset_id} className="w-16">
                        <div className="logo-thumb-checker flex h-16 w-16 items-center justify-center rounded border border-rule">
                          {member.has_thumbnail ? (
                            <img
                              src={thumbUrl(member.asset_id)}
                              alt={member.current_filename || ''}
                              className="max-h-full max-w-full object-contain"
                            />
                          ) : (
                            <span className="px-1 text-[10px] text-ink-faint">No thumb</span>
                          )}
                        </div>
                        <figcaption className="mt-0.5 truncate text-[10px] text-ink-faint" title={member.current_filename}>
                          {member.current_filename || '—'}
                        </figcaption>
                        <ActionButton
                          type="button"
                          size="sm"
                          disabled={busy}
                          onClick={() => splitMember(member)}
                        >
                          Split
                        </ActionButton>
                      </figure>
                    ))}
                  </div>
                </div>
              ) : null}
              <p className="text-xs text-ink-faint">Current: {selected.current_filename}</p>
              {selected.assist ? (
                <div className="space-y-2 rounded border border-rule bg-surface/50 p-3 text-xs text-ink-muted">
                  <p className="font-medium text-ink">
                    Organize assist{' '}
                    <span className="font-normal text-ink-faint">
                      ({selected.source || '—'}
                      {selected.assist.backend ? ` · ${selected.assist.backend}` : ''}
                      {selected.assist.llm_used ? ' · LLM' : ''})
                    </span>
                  </p>
                  {selected.assist.ocr_text || selected.assist.text_match?.line ? (
                    <p>
                      {selected.assist.text_match?.line || (
                        <>
                          Text reads:{' '}
                          <span className="text-ink">{selected.assist.ocr_text}</span>
                        </>
                      )}
                    </p>
                  ) : null}
                  {selected.assist.suggested_name ? (
                    <div className="flex flex-wrap items-center gap-2">
                      <span>
                        Suggested name:{' '}
                        <span className="font-mono text-ink">{suggestedFilenameForProposal(selected)}</span>
                      </span>
                      <ActionButton
                        type="button"
                        size="sm"
                        disabled={busy}
                        onClick={takeSuggestedName}
                      >
                        Use suggested name (T)
                      </ActionButton>
                    </div>
                  ) : null}
                  {Array.isArray(selected.assist.folders) && selected.assist.folders.length ? (
                    <ul className="space-y-2">
                      {selected.assist.folders.slice(0, 5).map((folder) => (
                        <li key={`${folder.folder}-${folder.reason}`} className="list-none">
                          <div>
                            {folder.folder}{' '}
                            <span className="text-ink-faint">
                              ({folder.reason} {(folder.score ?? 0).toFixed(2)}
                              {folder.precheck ? ' · precheck' : ''})
                            </span>
                          </div>
                          {Array.isArray(folder.neighbours) && folder.neighbours.length ? (
                            <div className="mt-1">
                              <p className="text-ink-faint">Looks like these</p>
                              <div className="mt-1 flex flex-wrap gap-2">
                                {folder.neighbours.slice(0, 3).map((neighbour) => (
                                  <figure
                                    key={`${folder.folder}-${neighbour.content_hash || neighbour.filename}`}
                                    className="w-16"
                                  >
                                    <div className="logo-thumb-checker flex h-16 w-16 items-center justify-center rounded border border-rule">
                                      {neighbour.content_hash ? (
                                        <img
                                          src={libraryThumbUrl(neighbour.content_hash)}
                                          alt={neighbour.filename || neighbour.folder || 'Neighbour'}
                                          className="max-h-full max-w-full object-contain"
                                        />
                                      ) : (
                                        <span className="px-1 text-[10px] text-ink-faint">No thumb</span>
                                      )}
                                    </div>
                                    <figcaption className="mt-0.5 truncate text-[10px] text-ink-faint" title={neighbour.filename}>
                                      {neighbour.filename || neighbour.folder || '—'}
                                    </figcaption>
                                  </figure>
                                ))}
                              </div>
                            </div>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  {Array.isArray(selected.assist.degraded) && selected.assist.degraded.length ? (
                    <p className="text-ink-faint">
                      Degraded: {selected.assist.degraded.join(', ')}
                    </p>
                  ) : null}
                  {selected.rationale ? (
                    <p className="break-words text-ink-faint" title={selected.rationale}>
                      {selected.rationale}
                    </p>
                  ) : null}
                </div>
              ) : selected.rationale ? (
                <p className="break-words text-xs text-ink-faint" title={selected.rationale}>
                  {selected.rationale}
                </p>
              ) : null}
              <label className="block text-sm">
                <span className="mb-1 block text-ink-muted">Proposed filename</span>
                <input
                  className="w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-sm text-ink"
                  value={draftName}
                  onChange={(event) => setDraftName(event.target.value)}
                />
              </label>
              <label className="block text-sm">
                <span className="mb-1 block text-ink-muted">Reviewer note</span>
                <textarea
                  className="w-full rounded border border-rule bg-surface px-3 py-2 text-sm text-ink"
                  rows={2}
                  value={draftNote}
                  onChange={(event) => setDraftNote(event.target.value)}
                />
              </label>
              <div>
                <p className="mb-2 text-ink-muted">
                  Proposed categories{' '}
                  <span className="text-ink-faint">
                    ({draftCats.length} selected · {categories.length} total)
                  </span>
                </p>
                <input
                  className="mb-2 w-full rounded border border-rule bg-surface px-3 py-2 text-sm text-ink"
                  value={catFilter}
                  onChange={(event) => setCatFilter(event.target.value)}
                  placeholder="Filter categories…"
                />
                <div className="max-h-64 space-y-2 overflow-auto rounded border border-rule p-3">
                  {filteredCategories.map((cat) => (
                    <label key={cat.category_id} className="flex items-center gap-3 text-sm">
                      <input
                        type="checkbox"
                        className={XL_CHECKBOX_CLASS}
                        checked={draftCats.includes(cat.category_id)}
                        onChange={() => toggleCat(cat.category_id)}
                      />
                      <span>
                        {cat.name}{' '}
                        <span className="text-ink-faint">
                          ({FAMILY_LABELS[cat.family] || cat.family})
                        </span>
                      </span>
                    </label>
                  ))}
                  {!categories.length ? (
                    <p className="text-sm text-ink-faint">No categories yet — use Folder Manager to create some.</p>
                  ) : null}
                  {categories.length && !filteredCategories.length ? (
                    <p className="text-sm text-ink-faint">No categories match that filter.</p>
                  ) : null}
                </div>
              </div>
              <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap">
                <ActionButton type="button" size="xl" disabled={busy} onClick={saveEdits}>
                  Save edits
                </ActionButton>
                <ActionButton
                  type="button"
                  size="xl"
                  disabled={busy || !suggestedFilenameForProposal(selected)}
                  onClick={takeSuggestedName}
                >
                  Take suggestion (T)
                </ActionButton>
                <ActionButton
                  type="button"
                  size="xl"
                  tone="accent"
                  disabled={busy || Boolean(selectedCard?.requires_edit)}
                  onClick={() => decideOne('approve')}
                >
                  Approve (A)
                </ActionButton>
                <ActionButton type="button" size="xl" disabled={busy} onClick={() => decideOne('reject')}>
                  Reject (R)
                </ActionButton>
                <ActionButton type="button" size="xl" disabled={busy} onClick={() => decideOne('defer')}>
                  Defer (D)
                </ActionButton>
                <ActionButton type="button" size="xl" disabled={busy} onClick={skipCurrent}>
                  Skip (S)
                </ActionButton>
              </div>
              <p className="text-xs text-ink-faint">
                {selectedIsGroup
                  ? 'Group approve writes one Operations batch (one rollback). Names stay per member.'
                  : 'writes_disk: false · apply_phase: 3 · shortcuts never bypass Apply preview'}
              </p>
            </div>
          ) : (
            <p className="text-sm text-ink-muted">Select a proposal to review.</p>
          )}
        </Panel>
      </div>
      {confirmDialog}
    </div>
  )
}

function OverviewPanel({
  overview,
  onScan,
  onCancel,
  onGenerateProposals,
  onCancelProposals,
  onRebuildFolderIndex,
  busy,
  visualAssist = true,
  onVisualAssistChange,
  llmRefine = false,
  onLlmRefineChange,
  onOpenSettings,
}) {
  const scan = overview?.scan
  const proposalJob = overview?.proposal_job
  const byStatus = overview?.by_status || {}
  const statusEntries = Object.entries(byStatus)
  const proposalCounts = overview?.proposals || {}
  const assist = overview?.organize_assist || {}
  const staging = overview?.staging || {}
  const pendingConvert = overview?.pending_convert ?? staging.pending_convert ?? 0
  const pendingOrganize = overview?.pending_organize ?? staging.pending_organize ?? overview?.pending_review ?? 0
  const unreviewedDupes =
    overview?.unreviewed_duplicates ?? staging.unreviewed_duplicates ?? overview?.duplicate_groups_unreviewed ?? 0

  return (
    <div className="space-y-6">
      <Panel
        title="Staging queues"
        subtitle="Counts match the backend overview — convert folder, Organize pending review, and unreviewed duplicate groups."
        action={
          onOpenSettings ? (
            <ActionButton type="button" tone="default" onClick={onOpenSettings}>
              Open Settings
            </ActionButton>
          ) : null
        }
      >
        <div className="grid gap-4 sm:grid-cols-3">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Pending convert</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{pendingConvert}</p>
            <p className="mt-1 text-xs text-ink-faint">
              Non-PNG files in{' '}
              <code className="text-ink">{staging.convert_queue_path || 'zzz toBePNGed'}</code>
            </p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Pending organize</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{pendingOrganize}</p>
            <p className="mt-1 text-xs text-ink-faint">Proposals awaiting review (pending + uncertain)</p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Unreviewed dupes</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{unreviewedDupes}</p>
            <p className="mt-1 text-xs text-ink-faint">
              Exact {staging.unreviewed_exact ?? overview?.duplicate_groups_unreviewed ?? 0}
              {' · '}Soft {staging.unreviewed_soft ?? overview?.duplicates?.soft_match_groups_unreviewed ?? 0}
              {' · '}Visual {staging.unreviewed_variants ?? overview?.variant_groups_unreviewed ?? 0}
            </p>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          <PillBadge tone="warning" label="Pending convert" value={String(pendingConvert)} />
          <PillBadge tone="warning" label="Pending organize" value={String(pendingOrganize)} />
          <PillBadge tone="warning" label="Unreviewed dupes" value={String(unreviewedDupes)} />
          <PillBadge tone="accent" label="Pending imports" value={String(overview?.pending_imports ?? 0)} />
          <PillBadge tone="success" label="Ready to apply" value={String(overview?.ready_to_apply ?? 0)} />
        </div>
      </Panel>

      <Panel
        title="Repository"
        subtitle="Indexed metadata is the source of truth. Scans are read-only and never overwrite Active or Historical logos."
        action={
          <div className="flex flex-wrap gap-2">
            {scan?.running ? (
              <ActionButton type="button" tone="danger" disabled={busy} onClick={onCancel}>
                Cancel scan
              </ActionButton>
            ) : (
              <ActionButton type="button" tone="accent" disabled={busy} onClick={onScan}>
                {busy ? 'Starting…' : 'Scan repository'}
              </ActionButton>
            )}
          </div>
        }
      >
        <StatusBanner
          tone="accent"
          message={
            overview?.scan_behavior ||
            'Incremental scan: unchanged path/size/mtime files are skipped — re-running the same folder only re-hashes new or modified files.'
          }
        />
        <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Total assets</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{overview?.total_assets ?? 0}</p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Pending review</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{overview?.pending_review ?? 0}</p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Ready to apply</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{overview?.ready_to_apply ?? 0}</p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Exact dup groups</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">{overview?.duplicate_groups ?? 0}</p>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Dupes unreviewed</p>
            <p className="mt-1 font-display text-3xl font-bold text-ink">
              {overview?.duplicate_groups_unreviewed ?? 0}
            </p>
          </div>
          {statusEntries.map(([status, count]) => (
            <div key={status}>
              <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">{status}</p>
              <p className="mt-1 font-display text-3xl font-bold text-ink">{count}</p>
            </div>
          ))}
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          {Object.entries(overview?.by_repository || {}).map(([repo, count]) => (
            <PillBadge key={repo} tone="default" label={repo} value={String(count)} />
          ))}
        </div>
        <p className="mt-4 text-sm text-ink-muted">
          Game logos: <code className="text-ink">{overview?.game_logos_dir}</code>
        </p>
        <p className="mt-1 text-sm text-ink-muted">
          New library:{' '}
          {overview?.new_library_available ? (
            <code className="text-ink">{overview?.new_library_root}</code>
          ) : (
            <span>not found (set OOTP_LOGO_LIBRARY_ROOT to include unsorted logos)</span>
          )}
        </p>
        {scan?.running || scan?.message ? (
          <div className="mt-4">
            <StatusBanner
              tone={scan?.running ? 'warning' : 'success'}
              message={
                scan?.running
                  ? `${scan.phase || 'scanning'}: ${scan.message || 'Working…'} (seen ${scan.files_seen || 0}, skipped unchanged ${scan.files_skipped || 0})`
                  : scan?.message || 'Idle'
              }
            />
          </div>
        ) : null}
        {overview?.last_run ? (
          <div className="mt-3 flex flex-wrap gap-2 text-xs text-ink-faint">
            <PillBadge tone="default" label="Last walked" value={String(overview.last_run.files_seen ?? 0)} />
            <PillBadge tone="accent" label="Changed/new" value={String(overview.last_run.files_upserted ?? 0)} />
            <PillBadge tone="success" label="Unchanged skipped" value={String(overview.last_run.files_skipped ?? 0)} />
          </div>
        ) : null}
        {overview?.last_scan_at ? (
          <p className="mt-3 text-xs text-ink-faint">
            Last scan: {overview.last_scan_at} ({overview.last_scan_status || '—'})
          </p>
        ) : (
          <p className="mt-3 text-xs text-ink-faint">No scan yet — run Scan repository to build the inventory.</p>
        )}
      </Panel>

      <Panel
        title="Proposal generation"
        subtitle="Naming Rules + optional CLIP/OCR assist for New logos. Never renames or moves files — review in Organize Logos."
        action={
          <div className="flex flex-wrap gap-2">
            {proposalJob?.running ? (
              <ActionButton type="button" tone="danger" disabled={busy} onClick={onCancelProposals}>
                Cancel generation
              </ActionButton>
            ) : (
              <ActionButton type="button" tone="accent" disabled={busy} onClick={onGenerateProposals}>
                {busy ? 'Starting…' : 'Generate for New'}
              </ActionButton>
            )}
            <ActionButton
              type="button"
              disabled={busy || proposalJob?.running}
              onClick={onRebuildFolderIndex}
            >
              Rebuild folder vote index
            </ActionButton>
          </div>
        }
      >
        <div className="flex flex-wrap gap-2">
          <PillBadge tone="warning" label="Pending" value={String(proposalCounts.pending ?? 0)} />
          <PillBadge tone="warning" label="Uncertain" value={String(proposalCounts.uncertain ?? 0)} />
          <PillBadge tone="danger" label="Collisions" value={String(proposalCounts.collisions ?? 0)} />
          <PillBadge tone="success" label="Ready to apply" value={String(proposalCounts.ready_to_apply ?? overview?.ready_to_apply ?? 0)} />
        </div>
        <label className="mt-4 flex items-center gap-3 text-sm text-ink">
          <input
            type="checkbox"
            className={XL_CHECKBOX_CLASS}
            checked={visualAssist}
            disabled={busy || proposalJob?.running}
            onChange={(event) => onVisualAssistChange?.(event.target.checked)}
          />
          Visual + OCR assist (CLIP/handcrafted + RapidOCR, Tesseract fallback)
        </label>
        <label className="mt-3 flex items-center gap-3 text-sm text-ink">
          <input
            type="checkbox"
            className={XL_CHECKBOX_CLASS}
            checked={Boolean(llmRefine) && Boolean(assist.llm_refine_available)}
            disabled={busy || proposalJob?.running || !assist.llm_refine_available || !visualAssist}
            onChange={(event) => onLlmRefineChange?.(event.target.checked)}
          />
          Local CLIP refine low-confidence suggestions
          {!assist.llm_refine_enabled
            ? ' (feature flag off — enable in Settings / OOTP_LOGO_LLM_REFINE)'
            : !assist.llm_local_ready
              ? ' (local CLIP text model not ready yet)'
              : ''}
        </label>
        <p className="mt-2 text-xs text-ink-faint">
          Assist:{' '}
          {assist.ocr
            ? `OCR ready (${assist.ocr_backend || 'rapidocr'})`
            : 'OCR unavailable'}
          {' · '}
          {assist.clip_runtime ? 'CLIP ready' : assist.numpy ? 'handcrafted fallback' : 'no visual backend'}
          {' · '}
          {assist.index_loaded
            ? `vote index ${assist.index_logos || 0} logos / ${assist.index_folders || 0} folders (${assist.index_backend || '—'}, k=${assist.knn_k || 15})`
            : 'no folder vote index yet (OCR/heuristics still run)'}
          {' · '}
          Local CLIP {assist.llm_refine_available ? 'available' : 'off by default'}
        </p>
        {proposalJob?.running || proposalJob?.message ? (
          <div className="mt-4">
            <StatusBanner
              tone={proposalJob?.running ? 'warning' : 'success'}
              message={
                proposalJob?.running
                  ? `${proposalJob.phase || 'generating'}: ${proposalJob.message || 'Working…'} (seen ${proposalJob.assets_seen || 0})`
                  : proposalJob?.message || 'Idle'
              }
            />
          </div>
        ) : null}
        {overview?.last_proposal_run_at ? (
          <p className="mt-3 text-xs text-ink-faint">
            Last generation: {overview.last_proposal_run_at} ({overview.last_proposal_run_status || '—'})
          </p>
        ) : (
          <p className="mt-3 text-xs text-ink-faint">
            No proposal run yet — generate after a scan. Active/Historical stay protected.
          </p>
        )}
      </Panel>

      <Panel
        title="Duplicates"
        subtitle="Exact SHA-256, soft name/size/stem, and visual near-duplicates (SIM-536). Never auto-deleted."
      >
        <div className="flex flex-wrap gap-2">
          <PillBadge
            tone="warning"
            label="Exact groups"
            value={String(overview?.duplicates?.duplicate_groups ?? overview?.duplicate_groups ?? 0)}
          />
          <PillBadge
            tone="warning"
            label="Exact unreviewed"
            value={String(
              overview?.duplicates?.duplicate_groups_unreviewed ??
                overview?.duplicate_groups_unreviewed ??
                0,
            )}
          />
          <PillBadge
            tone="accent"
            label="Soft matches"
            value={String(overview?.duplicates?.soft_match_groups ?? 0)}
          />
          <PillBadge
            tone="accent"
            label="Soft unreviewed"
            value={String(overview?.duplicates?.soft_match_groups_unreviewed ?? 0)}
          />
          <PillBadge
            tone="accent"
            label="Visual variants"
            value={String(overview?.duplicates?.variant_groups ?? overview?.variant_groups ?? 0)}
          />
          <PillBadge
            tone="warning"
            label="Variants unreviewed"
            value={String(
              overview?.duplicates?.variant_groups_unreviewed ??
                overview?.variant_groups_unreviewed ??
                0,
            )}
          />
        </div>
        <p className="mt-3 text-sm text-ink-muted">
          Exact duplicates share bytes. Soft matches are New vs Active/Historical with the same name, size+stem,
          or size but different hashes. Visual variants cluster different hashes by CLIP / handcrafted similarity
          — build the embed index in Duplicates → Visual variants.
        </p>
      </Panel>

      <Panel
        title="Recent operations"
        subtitle="Scan, proposal generation, apply, import, convert, and duplicate deletes appear here."
      >
        {overview?.operations_running?.running ? (
          <div className="mb-3">
            <StatusBanner
              tone="warning"
              message={`Job running: ${
                overview.operations_running.jobs?.[0]?.message ||
                overview.apply_job?.message ||
                'in progress'
              }`}
            />
          </div>
        ) : null}
        <ul className="space-y-2 text-sm">
          {(overview?.recent_operations || []).map((op) => (
            <li key={op.operation_id} className="flex flex-wrap items-center gap-2 text-ink-muted">
              <PillBadge
                tone={OPERATION_STATUS_TONES[op.status] || 'default'}
                label={op.status}
              />
              <span className="font-medium text-ink">{op.action_type}</span>
              <span className="text-xs text-ink-faint">
                {op.applied_count}/{op.total_items} · {op.created_at}
              </span>
              {op.message ? <span className="w-full text-xs text-ink-faint">{op.message}</span> : null}
            </li>
          ))}
          {!(overview?.recent_operations || []).length ? (
            <li className="text-ink-muted">
              No operations yet — run Scan repository or Generate for New; both write history now.
            </li>
          ) : null}
        </ul>
        {overview?.operations_running?.sync_note ? (
          <p className="mt-3 text-xs text-ink-faint">{overview.operations_running.sync_note}</p>
        ) : null}
      </Panel>

      <Panel title="Safety guardrails" subtitle="Always visible — not just docs.">
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="rounded border border-rule bg-surface px-3 py-3">
            <PillBadge tone="accent" value="Protected" />
            <p className="mt-2 text-sm text-ink">Active / Historical never become New on scan.</p>
            <p className="mt-1 text-xs text-ink-faint">Entity logo assignments stay untouched.</p>
          </div>
          <div className="rounded border border-rule bg-surface px-3 py-3">
            <PillBadge tone="success" value="Review first" />
            <p className="mt-2 text-sm text-ink">Proposals are metadata until you Apply ready.</p>
            <p className="mt-1 text-xs text-ink-faint">Collisions block silent overwrite.</p>
          </div>
          <div className="rounded border border-rule bg-surface px-3 py-3">
            <PillBadge tone="warning" value="Duplicates" />
            <p className="mt-2 text-sm text-ink">No auto-delete. You pick what to remove.</p>
            <p className="mt-1 text-xs text-ink-faint">Deletes move to trash and log in Operations.</p>
          </div>
          <div className="rounded border border-rule bg-surface px-3 py-3">
            <PillBadge tone="default" value="Incremental" />
            <p className="mt-2 text-sm text-ink">Re-scan skips unchanged path/size/mtime.</p>
            <p className="mt-1 text-xs text-ink-faint">Organize ≠ assign to a team or league.</p>
          </div>
        </div>
      </Panel>

      <NamingRulesPanel />
    </div>
  )
}

function BrowsePanel() {
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('')
  const [repository, setRepository] = useState('')
  const [categoryId, setCategoryId] = useState('')
  const [categories, setCategories] = useState([])
  const [view, setView] = useState('grid')
  const [data, setData] = useState(null)
  const [selected, setSelected] = useState(null)
  const [detail, setDetail] = useState(null)
  const [memberDraft, setMemberDraft] = useState([])
  const [memberBusy, setMemberBusy] = useState(false)
  const [memberNotice, setMemberNotice] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [offset, setOffset] = useState(0)
  const limit = 48

  useEffect(() => {
    getJson('/api/logo-management/categories')
      .then((result) => setCategories(result.items || []))
      .catch(() => setCategories([]))
  }, [])

  const queryPath = useMemo(() => {
    const params = new URLSearchParams()
    if (q.trim()) params.set('q', q.trim())
    if (status) params.set('status', status)
    if (repository) params.set('repository', repository)
    if (categoryId) params.set('category_id', categoryId)
    params.set('limit', String(limit))
    params.set('offset', String(offset))
    return `/api/logo-management/assets?${params.toString()}`
  }, [q, status, repository, categoryId, offset])

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const result = await getJson(queryPath)
      setData(result)
      if (result.items?.length && !selected) {
        setSelected(result.items[0])
      }
    } catch (err) {
      setError(err)
    } finally {
      setLoading(false)
    }
  }, [queryPath, selected])

  useEffect(() => {
    const handle = setTimeout(() => {
      load()
    }, 200)
    return () => clearTimeout(handle)
  }, [load])

  const libraryFilterKey = `${q}|${status}|${repository}|${categoryId}`
  const [seenLibraryFilterKey, setSeenLibraryFilterKey] = useState(libraryFilterKey)
  if (seenLibraryFilterKey !== libraryFilterKey) {
    setSeenLibraryFilterKey(libraryFilterKey)
    setOffset(0)
  }

  const selectedAssetId = selected?.asset_id || null
  const [seenAssetId, setSeenAssetId] = useState(selectedAssetId)
  if (seenAssetId !== selectedAssetId) {
    setSeenAssetId(selectedAssetId)
    if (!selectedAssetId) {
      setDetail(null)
      setMemberDraft([])
    }
  }

  useEffect(() => {
    if (!selectedAssetId) {
      return undefined
    }
    let cancelled = false
    getJson(`/api/logo-management/assets/${selectedAssetId}`)
      .then((asset) => {
        if (cancelled) return
        setDetail(asset)
        setMemberDraft((asset.categories || []).map((c) => c.category_id))
        setMemberNotice(null)
      })
      .catch(() => {
        if (!cancelled) setDetail(selected)
      })
    return () => {
      cancelled = true
    }
  }, [selectedAssetId, selected])

  async function saveMemberships() {
    if (!selected?.asset_id) return
    setMemberBusy(true)
    setMemberNotice(null)
    try {
      const result = await putJson(`/api/logo-management/assets/${selected.asset_id}/memberships`, {
        category_ids: memberDraft,
      })
      setDetail((prev) => ({
        ...(prev || selected),
        categories: result.memberships || [],
        overlaps_by_family: result.overlaps_by_family || {},
        status: result.status,
      }))
      setMemberNotice({
        tone: 'success',
        message: `Saved ${result.count} membership(s). Status unchanged (${result.status}).`,
      })
      await load()
    } catch (err) {
      setMemberNotice({ tone: 'error', message: err?.message || 'Could not save memberships.' })
    } finally {
      setMemberBusy(false)
    }
  }

  function toggleMembership(catId) {
    setMemberDraft((prev) =>
      prev.includes(catId) ? prev.filter((id) => id !== catId) : [...prev, catId],
    )
  }

  const items = data?.items || []
  const total = data?.total || 0
  const shown = detail || selected
  const categoriesByFamily = useMemo(() => {
    const groups = { location: [], letter: [], object: [] }
    for (const cat of categories) {
      if (groups[cat.family]) groups[cat.family].push(cat)
    }
    return groups
  }, [categories])

  return (
    <div className="space-y-4">
      <Panel title="Browse Logos" subtitle="Search indexed metadata. Filter by category without walking the filesystem.">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:flex-wrap">
          <label className="flex-1 min-w-[12rem] text-sm">
            <span className="mb-1 block text-ink-muted">Search</span>
            <input
              className="w-full rounded border border-rule bg-surface px-3 py-2 text-ink"
              value={q}
              onChange={(event) => setQ(event.target.value)}
              placeholder="Filename, path, or folder tag"
            />
          </label>
          <label className="text-sm">
            <span className="mb-1 block text-ink-muted">Status</span>
            <select
              className="rounded border border-rule bg-surface px-3 py-2 text-ink"
              value={status}
              onChange={(event) => setStatus(event.target.value)}
            >
              <option value="">All</option>
              <option value="Active">Active</option>
              <option value="Historical">Historical</option>
              <option value="New">New</option>
              <option value="Error">Error</option>
            </select>
          </label>
          <label className="text-sm">
            <span className="mb-1 block text-ink-muted">Repository</span>
            <select
              className="rounded border border-rule bg-surface px-3 py-2 text-ink"
              value={repository}
              onChange={(event) => setRepository(event.target.value)}
            >
              <option value="">All</option>
              <option value="game">Game</option>
              <option value="new">New</option>
            </select>
          </label>
          <label className="text-sm min-w-[10rem]">
            <span className="mb-1 block text-ink-muted">Category</span>
            <select
              className="rounded border border-rule bg-surface px-3 py-2 text-ink"
              value={categoryId}
              onChange={(event) => setCategoryId(event.target.value)}
            >
              <option value="">All</option>
              {categories.map((cat) => (
                <option key={cat.category_id} value={cat.category_id}>
                  {FAMILY_LABELS[cat.family] || cat.family}: {cat.name}
                </option>
              ))}
            </select>
          </label>
          <div className="flex gap-2">
            <ActionButton type="button" tone={view === 'grid' ? 'accent' : 'default'} onClick={() => setView('grid')}>
              Grid
            </ActionButton>
            <ActionButton type="button" tone={view === 'list' ? 'accent' : 'default'} onClick={() => setView('list')}>
              List
            </ActionButton>
          </div>
        </div>
        <p className="mt-3 text-xs text-ink-faint">
          {loading ? 'Searching…' : `${total.toLocaleString()} matching assets`}
        </p>
        {error ? <ErrorState error={error} onRetry={load} /> : null}
      </Panel>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div>
          {view === 'grid' ? (
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 xl:grid-cols-6">
              {items.map((item) => (
                <button
                  key={item.asset_id}
                  type="button"
                  onClick={() => setSelected(item)}
                  className={`rounded border p-2 text-left transition ${
                    selected?.asset_id === item.asset_id
                      ? 'border-accent bg-surface'
                      : 'border-rule bg-surface/60 hover:border-ink-faint'
                  }`}
                >
                  <div className="logo-thumb-checker flex aspect-square items-center justify-center">
                    {item.has_thumbnail ? (
                      <img
                        src={thumbUrl(item.asset_id)}
                        alt={item.filename}
                        className="max-h-full max-w-full bg-transparent object-contain"
                        loading="lazy"
                      />
                    ) : (
                      <span className="text-xs text-ink-faint">No thumb</span>
                    )}
                  </div>
                  <p className="mt-2 truncate text-xs font-medium text-ink" title={item.filename}>
                    {item.filename}
                  </p>
                  <PillBadge tone={STATUS_TONES[item.status] || 'default'} value={item.status} />
                </button>
              ))}
            </div>
          ) : (
            <div className="overflow-hidden rounded border border-rule">
              <table className="min-w-full text-left text-sm">
                <thead className="bg-surface text-xs uppercase tracking-wide text-ink-faint">
                  <tr>
                    <th className="px-3 py-2">Filename</th>
                    <th className="px-3 py-2">Status</th>
                    <th className="px-3 py-2">Categories</th>
                    <th className="px-3 py-2">Repo</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => (
                    <tr
                      key={item.asset_id}
                      className={`cursor-pointer border-t border-rule ${
                        selected?.asset_id === item.asset_id ? 'bg-surface' : 'hover:bg-surface/70'
                      }`}
                      onClick={() => setSelected(item)}
                    >
                      <td className="px-3 py-2 font-medium text-ink">{item.filename}</td>
                      <td className="px-3 py-2">{item.status}</td>
                      <td className="px-3 py-2 text-ink-muted">
                        {(item.categories || []).map((c) => c.name).join(', ') || item.folder_tag || '—'}
                      </td>
                      <td className="px-3 py-2 text-ink-muted">{item.repository}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="mt-4 flex items-center justify-between">
            <ActionButton
              type="button"
              disabled={offset <= 0 || loading}
              onClick={() => setOffset((value) => Math.max(0, value - limit))}
            >
              Previous
            </ActionButton>
            <span className="text-xs text-ink-faint">
              {total === 0 ? '0' : `${offset + 1}–${Math.min(offset + limit, total)}`} of {total}
            </span>
            <ActionButton
              type="button"
              disabled={offset + limit >= total || loading}
              onClick={() => setOffset((value) => value + limit)}
            >
              Next
            </ActionButton>
          </div>
        </div>

        <Panel title="Detail" subtitle="Memberships are tags — asset ID and files stay put.">
          {shown ? (
            <div className="space-y-3 text-sm">
              <div className="logo-thumb-checker flex aspect-square items-center justify-center rounded border border-rule">
                {shown.has_thumbnail ? (
                  <img
                    src={thumbUrl(shown.asset_id)}
                    alt={shown.filename}
                    className="max-h-full max-w-full bg-transparent object-contain"
                  />
                ) : (
                  <span className="text-ink-faint">No thumbnail</span>
                )}
              </div>
              <p className="break-all font-medium text-ink">{shown.filename}</p>
              <PillBadge tone={STATUS_TONES[shown.status] || 'default'} value={shown.status} />
              <dl className="space-y-1 text-ink-muted">
                <div>
                  <dt className="inline text-ink-faint">Asset ID: </dt>
                  <dd className="inline break-all">{shown.asset_id}</dd>
                </div>
                <div>
                  <dt className="inline text-ink-faint">Path: </dt>
                  <dd className="inline break-all text-xs">{shown.path}</dd>
                </div>
              </dl>

              <div className="border-t border-rule pt-3">
                <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">
                  Category memberships
                </p>
                <p className="mt-1 text-xs text-ink-faint">
                  Multi letter/object OK. Edits never change Active/Historical or entity logo paths.
                </p>
                {Object.entries(categoriesByFamily).map(([family, cats]) =>
                  cats.length ? (
                    <div key={family} className="mt-2">
                      <p className="text-xs font-medium text-ink">{FAMILY_LABELS[family]}</p>
                      <div className="mt-1 max-h-28 space-y-1 overflow-y-auto">
                        {cats.map((cat) => (
                          <label key={cat.category_id} className="flex items-center gap-3 text-sm text-ink-muted">
                            <input
                              type="checkbox"
                              className={XL_CHECKBOX_CLASS}
                              checked={memberDraft.includes(cat.category_id)}
                              onChange={() => toggleMembership(cat.category_id)}
                            />
                            <span>{cat.name}</span>
                          </label>
                        ))}
                      </div>
                    </div>
                  ) : null,
                )}
                {detail?.overlaps_by_family && Object.keys(detail.overlaps_by_family).length ? (
                  <p className="mt-2 text-xs text-ink-muted">
                    Overlaps:{' '}
                    {Object.entries(detail.overlaps_by_family)
                      .map(([fam, items]) => `${fam}×${items.length}`)
                      .join(', ')}
                  </p>
                ) : null}
                <div className="mt-3">
                  <ActionButton type="button" size="xl" tone="accent" disabled={memberBusy} onClick={saveMemberships}>
                    {memberBusy ? 'Saving…' : 'Save memberships'}
                  </ActionButton>
                </div>
                {memberNotice ? (
                  <div className="mt-2">
                    <StatusBanner tone={memberNotice.tone} message={memberNotice.message} />
                  </div>
                ) : null}
              </div>
            </div>
          ) : (
            <p className="text-sm text-ink-muted">Select an asset to inspect.</p>
          )}
        </Panel>
      </div>
    </div>
  )
}

function FolderManagerPanel() {
  const [categories, setCategories] = useState([])
  const [families, setFamilies] = useState([])
  const [selectedId, setSelectedId] = useState(null)
  const [selected, setSelected] = useState(null)
  const [assets, setAssets] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [busy, setBusy] = useState(false)

  const [newName, setNewName] = useState('')
  const [newFamily, setNewFamily] = useState('object')
  const [newParent, setNewParent] = useState('')
  const [renameValue, setRenameValue] = useState('')
  const [reparentTo, setReparentTo] = useState('')
  const [mergeTarget, setMergeTarget] = useState('')
  const [mergePreview, setMergePreview] = useState(null)
  const [deletePreview, setDeletePreview] = useState(null)
  const [bulkAssetIds, setBulkAssetIds] = useState('')
  const [familyFilter, setFamilyFilter] = useState('')

  const loadCategories = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const params = familyFilter ? `?family=${encodeURIComponent(familyFilter)}` : ''
      const data = await getJson(`/api/logo-management/categories${params}`)
      setCategories(data.items || [])
      setFamilies(data.families || [])
      return data.items || []
    } catch (err) {
      setError(err)
      return []
    } finally {
      setLoading(false)
    }
  }, [familyFilter])

  useEffect(() => {
    const handle = setTimeout(() => {
      loadCategories()
    }, 0)
    return () => clearTimeout(handle)
  }, [loadCategories])

  const [seenFolderSelectedId, setSeenFolderSelectedId] = useState(selectedId)
  if (seenFolderSelectedId !== selectedId) {
    setSeenFolderSelectedId(selectedId)
    if (!selectedId) {
      setSelected(null)
      setAssets(null)
      setRenameValue('')
      setDeletePreview(null)
      setMergePreview(null)
    }
  }

  useEffect(() => {
    if (!selectedId) {
      return undefined
    }
    let cancelled = false
    Promise.all([
      getJson(`/api/logo-management/categories/${selectedId}`),
      getJson(`/api/logo-management/categories/${selectedId}/assets?limit=24`),
      getJson(`/api/logo-management/categories/${selectedId}/preview-delete`),
    ])
      .then(([cat, assetPayload, delPreview]) => {
        if (cancelled) return
        setSelected(cat)
        setRenameValue(cat.name)
        setAssets(assetPayload)
        setDeletePreview(delPreview)
        setReparentTo(cat.parent_id || '')
      })
      .catch((err) => {
        if (!cancelled) setNotice({ tone: 'error', message: err?.message || 'Failed to load category.' })
      })
    return () => {
      cancelled = true
    }
  }, [selectedId])

  const sameFamilyOthers = useMemo(() => {
    if (!selected) return []
    return categories.filter(
      (c) => c.family === selected.family && c.category_id !== selected.category_id,
    )
  }, [categories, selected])

  async function handleCreate(event) {
    event.preventDefault()
    setBusy(true)
    setNotice(null)
    try {
      const created = await postJson('/api/logo-management/categories', {
        name: newName.trim(),
        family: newFamily,
        parent_id: newParent || null,
      })
      setNewName('')
      setNotice({ tone: 'success', message: `Created “${created.name}”.` })
      await loadCategories()
      setSelectedId(created.category_id)
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Create failed.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleRename() {
    if (!selectedId) return
    setBusy(true)
    setNotice(null)
    try {
      const updated = await patchJson(`/api/logo-management/categories/${selectedId}`, {
        name: renameValue.trim(),
      })
      setNotice({ tone: 'success', message: `Renamed to “${updated.name}”.` })
      await loadCategories()
      setSelected(updated)
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Rename failed.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleReparent() {
    if (!selectedId) return
    setBusy(true)
    setNotice(null)
    try {
      const body = reparentTo
        ? { parent_id: reparentTo }
        : { clear_parent: true }
      const updated = await patchJson(`/api/logo-management/categories/${selectedId}`, body)
      setNotice({ tone: 'success', message: 'Taxonomy parent updated (metadata only).' })
      await loadCategories()
      setSelected(updated)
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Reparent failed.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleMergePreview() {
    if (!selectedId || !mergeTarget) return
    setBusy(true)
    setNotice(null)
    try {
      const preview = await postJson('/api/logo-management/categories/merge/preview', {
        source_id: selectedId,
        target_id: mergeTarget,
      })
      setMergePreview(preview)
    } catch (err) {
      setMergePreview(null)
      setNotice({ tone: 'error', message: err?.message || 'Merge preview failed.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleMerge() {
    if (!selectedId || !mergeTarget) return
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson('/api/logo-management/categories/merge', {
        source_id: selectedId,
        target_id: mergeTarget,
      })
      setNotice({
        tone: 'success',
        message: `Merged: moved ${result.memberships_moved}, dropped ${result.memberships_dropped_as_overlap} overlaps. Assets deleted: ${result.assets_deleted}.`,
      })
      setSelectedId(mergeTarget)
      setMergeTarget('')
      setMergePreview(null)
      await loadCategories()
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Merge failed.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleDelete() {
    if (!selectedId || !deletePreview) return
    setBusy(true)
    setNotice(null)
    try {
      const params = new URLSearchParams()
      if (deletePreview.membership_count > 0) {
        params.set('force_remove_memberships', 'true')
      }
      if (deletePreview.child_count > 0) {
        params.set('clear_children_parent', 'true')
      }
      const qs = params.toString() ? `?${params.toString()}` : ''
      const result = await deleteJson(`/api/logo-management/categories/${selectedId}${qs}`)
      setNotice({
        tone: 'success',
        message: `Deleted category. Memberships removed: ${result.memberships_removed}. Assets deleted: ${result.assets_deleted}.`,
      })
      setSelectedId(null)
      await loadCategories()
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Delete failed.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleBulkAssign(mode) {
    const ids = bulkAssetIds
      .split(/[\s,]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (!selectedId || !ids.length) {
      setNotice({ tone: 'error', message: 'Select a category and paste one or more asset IDs.' })
      return
    }
    setBusy(true)
    setNotice(null)
    try {
      const path =
        mode === 'remove'
          ? '/api/logo-management/memberships/remove'
          : '/api/logo-management/memberships/assign'
      const result = await postJson(path, {
        asset_ids: ids,
        category_ids: [selectedId],
      })
      setNotice({
        tone: 'success',
        message:
          mode === 'remove'
            ? `Removed ${result.removed} membership(s). Status unchanged.`
            : `Added ${result.added} membership(s) (${result.skipped_existing} already present).`,
      })
      const assetPayload = await getJson(`/api/logo-management/categories/${selectedId}/assets?limit=24`)
      setAssets(assetPayload)
      const delPreview = await getJson(`/api/logo-management/categories/${selectedId}/preview-delete`)
      setDeletePreview(delPreview)
      await loadCategories()
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Bulk membership update failed.' })
    } finally {
      setBusy(false)
    }
  }

  const treeParents = useMemo(() => {
    const byId = Object.fromEntries(categories.map((c) => [c.category_id, c]))
    function depth(cat) {
      let d = 0
      let cur = cat
      const seen = new Set()
      while (cur?.parent_id && !seen.has(cur.category_id)) {
        seen.add(cur.category_id)
        cur = byId[cur.parent_id]
        d += 1
      }
      return d
    }
    return [...categories].sort((a, b) => {
      if (a.family !== b.family) return a.family.localeCompare(b.family)
      return a.name.localeCompare(b.name)
    }).map((cat) => ({ ...cat, depth: depth(cat) }))
  }, [categories])

  return (
    <div className="space-y-4">
      <Panel
        title="Folder Manager"
        subtitle="Editable taxonomy in metadata only — no Explorer, no disk moves (Phase 3)."
        action={
          <ActionButton
            type="button"
            size="xl"
            tone="accent"
            disabled={busy}
            onClick={async () => {
              setBusy(true)
              setNotice(null)
              try {
                const result = await postJson('/api/logo-management/categories/seed-from-library', {
                  force: true,
                })
                const assigned = result.memberships_added ?? 0
                setNotice({
                  tone: 'success',
                  message:
                    result.message ||
                    `Seeded ${result.inserted || 0} categories; assigned ${assigned} folder memberships.`,
                })
                await loadCategories()
              } catch (err) {
                setNotice({ tone: 'error', message: err?.message || 'Seed from library failed.' })
              } finally {
                setBusy(false)
              }
            }}
          >
            {busy ? 'Seeding…' : 'Seed from logos tree'}
          </ActionButton>
        }
      >
        <p className="text-sm text-ink-muted">
          Categories are membership tags on stable asset IDs. Create, rename, merge, and reparent freely;
          Active/Historical status and entity <code className="text-ink">logo_path</code> assignments never change.
          <strong className="font-semibold text-ink"> Seed from logos tree</strong> creates categories from
          top-level OneDrive folders and assigns every already-scanned file in those folders into the matching
          category (membership counts should no longer stay empty after a scan + seed).
        </p>
        {notice ? (
          <div className="mt-3">
            <StatusBanner tone={notice.tone} message={notice.message} />
          </div>
        ) : null}
        {error ? <ErrorState error={error} onRetry={loadCategories} /> : null}
      </Panel>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
        <Panel
          title="Taxonomy"
          subtitle={loading ? 'Loading…' : `${categories.length} categories`}
          action={
            <select
              className="rounded border border-rule bg-surface px-2 py-1 text-sm text-ink"
              value={familyFilter}
              onChange={(event) => setFamilyFilter(event.target.value)}
            >
              <option value="">All families</option>
              {(families.length
                ? families
                : Object.entries(FAMILY_LABELS).map(([id, label]) => ({ id, label }))
              ).map((fam) => (
                <option key={fam.id} value={fam.id}>
                  {fam.label}
                </option>
              ))}
            </select>
          }
        >
          <ul className="max-h-[28rem] space-y-1 overflow-y-auto text-sm">
            {treeParents.map((cat) => (
              <li key={cat.category_id} style={{ paddingLeft: `${cat.depth * 12}px` }}>
                <button
                  type="button"
                  onClick={() => setSelectedId(cat.category_id)}
                  className={`flex w-full items-center justify-between rounded px-2 py-1.5 text-left transition ${
                    selectedId === cat.category_id
                      ? 'bg-ink text-surface'
                      : 'text-ink hover:bg-surface'
                  }`}
                >
                  <span>
                    <span className="font-medium">{cat.name}</span>
                    <span className={`ml-2 text-[10px] uppercase tracking-wide ${
                      selectedId === cat.category_id ? 'text-surface/70' : 'text-ink-faint'
                    }`}>
                      {cat.family}
                    </span>
                  </span>
                  <span className={selectedId === cat.category_id ? 'text-surface/80' : 'text-ink-faint'}>
                    {cat.membership_count ?? 0}
                  </span>
                </button>
              </li>
            ))}
          </ul>

          <form onSubmit={handleCreate} className="mt-4 space-y-2 border-t border-rule pt-4">
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Create category</p>
            <input
              className="w-full rounded border border-rule bg-surface px-3 py-2 text-sm text-ink"
              value={newName}
              onChange={(event) => setNewName(event.target.value)}
              placeholder="Name"
              required
            />
            <div className="flex flex-wrap gap-2">
              <select
                className="rounded border border-rule bg-surface px-2 py-2 text-sm text-ink"
                value={newFamily}
                onChange={(event) => {
                  setNewFamily(event.target.value)
                  setNewParent('')
                }}
              >
                {Object.entries(FAMILY_LABELS).map(([id, label]) => (
                  <option key={id} value={id}>
                    {label}
                  </option>
                ))}
              </select>
              <select
                className="min-w-[8rem] flex-1 rounded border border-rule bg-surface px-2 py-2 text-sm text-ink"
                value={newParent}
                onChange={(event) => setNewParent(event.target.value)}
              >
                <option value="">Root (no parent)</option>
                {categories
                  .filter((c) => c.family === newFamily)
                  .map((c) => (
                    <option key={c.category_id} value={c.category_id}>
                      {c.name}
                    </option>
                  ))}
              </select>
              <ActionButton type="submit" tone="accent" disabled={busy || !newName.trim()}>
                Create
              </ActionButton>
            </div>
          </form>
        </Panel>

        <div className="space-y-4">
          {selected ? (
            <>
              <Panel title={selected.name} subtitle={`${FAMILY_LABELS[selected.family] || selected.family} · ${selected.membership_count ?? 0} memberships`}>
                <div className="flex flex-wrap gap-2">
                  <input
                    className="min-w-[10rem] flex-1 rounded border border-rule bg-surface px-3 py-2 text-sm text-ink"
                    value={renameValue}
                    onChange={(event) => setRenameValue(event.target.value)}
                  />
                  <ActionButton type="button" disabled={busy} onClick={handleRename}>
                    Rename
                  </ActionButton>
                </div>
                <div className="mt-3 flex flex-wrap gap-2">
                  <select
                    className="min-w-[10rem] flex-1 rounded border border-rule bg-surface px-2 py-2 text-sm text-ink"
                    value={reparentTo}
                    onChange={(event) => setReparentTo(event.target.value)}
                  >
                    <option value="">Root</option>
                    {sameFamilyOthers.map((c) => (
                      <option key={c.category_id} value={c.category_id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                  <ActionButton type="button" disabled={busy} onClick={handleReparent}>
                    Reparent
                  </ActionButton>
                </div>

                <div className="mt-4 border-t border-rule pt-3">
                  <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Merge into</p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <select
                      className="min-w-[10rem] flex-1 rounded border border-rule bg-surface px-2 py-2 text-sm text-ink"
                      value={mergeTarget}
                      onChange={(event) => {
                        setMergeTarget(event.target.value)
                        setMergePreview(null)
                      }}
                    >
                      <option value="">Choose target…</option>
                      {sameFamilyOthers.map((c) => (
                        <option key={c.category_id} value={c.category_id}>
                          {c.name} ({c.membership_count ?? 0})
                        </option>
                      ))}
                    </select>
                    <ActionButton type="button" disabled={busy || !mergeTarget} onClick={handleMergePreview}>
                      Preview
                    </ActionButton>
                    <ActionButton type="button" tone="accent" disabled={busy || !mergePreview} onClick={handleMerge}>
                      Merge
                    </ActionButton>
                  </div>
                  {mergePreview ? (
                    <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-ink-muted">
                      <li>Source memberships: {mergePreview.source_membership_count}</li>
                      <li>Target memberships: {mergePreview.target_membership_count}</li>
                      <li>Overlaps (dropped): {mergePreview.overlap_count}</li>
                      <li>Will move: {mergePreview.memberships_to_move}</li>
                      <li>Children to reparent: {mergePreview.child_count}</li>
                      <li>Assets deleted: 0</li>
                    </ul>
                  ) : null}
                </div>

                <div className="mt-4 border-t border-rule pt-3">
                  <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-ink-faint">Delete</p>
                  {deletePreview ? (
                    <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-ink-muted">
                      <li>Memberships to remove: {deletePreview.membership_count}</li>
                      <li>Children to lift to root: {deletePreview.child_count}</li>
                      <li>Assets / files deleted: 0</li>
                    </ul>
                  ) : null}
                  <div className="mt-2">
                    <ActionButton type="button" tone="danger" disabled={busy} onClick={handleDelete}>
                      Delete category
                    </ActionButton>
                  </div>
                </div>
              </Panel>

              <Panel title="Bulk memberships" subtitle="Paste asset IDs (from Browse detail). Status stays put.">
                <textarea
                  className="min-h-[4.5rem] w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-xs text-ink"
                  value={bulkAssetIds}
                  onChange={(event) => setBulkAssetIds(event.target.value)}
                  placeholder="asset-uuid-1&#10;asset-uuid-2"
                />
                <div className="mt-2 flex flex-wrap gap-2">
                  <ActionButton type="button" tone="accent" disabled={busy} onClick={() => handleBulkAssign('assign')}>
                    Assign to category
                  </ActionButton>
                  <ActionButton type="button" disabled={busy} onClick={() => handleBulkAssign('remove')}>
                    Remove from category
                  </ActionButton>
                </div>
              </Panel>

              <Panel title="Assets in category" subtitle={`${assets?.total ?? 0} indexed memberships`}>
                {(assets?.items || []).length ? (
                  <ul className="space-y-2 text-sm">
                    {assets.items.map((item) => (
                      <li key={item.asset_id} className="flex items-center gap-3">
                        <div className="logo-thumb-checker flex h-10 w-10 items-center justify-center rounded border border-rule">
                          {item.has_thumbnail ? (
                            <img
                              src={thumbUrl(item.asset_id)}
                              alt=""
                              className="max-h-full max-w-full object-contain"
                            />
                          ) : null}
                        </div>
                        <div className="min-w-0">
                          <p className="truncate font-medium text-ink">{item.filename}</p>
                          <p className="truncate text-xs text-ink-faint">{item.asset_id}</p>
                        </div>
                        <PillBadge tone={STATUS_TONES[item.status] || 'default'} value={item.status} />
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-ink-muted">No assets assigned yet.</p>
                )}
              </Panel>
            </>
          ) : (
            <Panel title="Category detail" subtitle="Select a category from the taxonomy.">
              <p className="text-sm text-ink-muted">
                Seeded defaults cover location/nickname, letter/cap, and object/theme families. Add children for
                hierarchy (e.g. Animals → Bears).
              </p>
            </Panel>
          )}
        </div>
      </div>
    </div>
  )
}

function OperationsPanel() {
  const [status, setStatus] = useState('')
  const [list, setList] = useState(null)
  const [selectedId, setSelectedId] = useState(null)
  const [detail, setDetail] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [busy, setBusy] = useState(false)
  const [rollbackPreview, setRollbackPreview] = useState(null)
  const { requestConfirm, confirmDialog } = useConfirmDialog()

  const loadList = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const params = new URLSearchParams()
      if (status) params.set('status', status)
      params.set('limit', '40')
      const data = await getJson(`/api/logo-management/operations?${params.toString()}`)
      setList(data)
      if (!selectedId && data.items?.length) {
        setSelectedId(data.items[0].operation_id)
      }
    } catch (err) {
      setError(err)
    } finally {
      setLoading(false)
    }
  }, [status, selectedId])

  const loadDetail = useCallback(async (operationId) => {
    if (!operationId) {
      setDetail(null)
      setRollbackPreview(null)
      return
    }
    try {
      const data = await getJson(`/api/logo-management/operations/${operationId}`)
      setDetail(data)
      if (data.reversible) {
        const preview = await getJson(
          `/api/logo-management/operations/${operationId}/rollback-preview`,
        )
        setRollbackPreview(preview)
      } else {
        setRollbackPreview(null)
      }
    } catch (err) {
      setNotice({ tone: 'error', title: 'Load failed', message: err?.message || 'Could not load operation.' })
    }
  }, [])

  useEffect(() => {
    const handle = setTimeout(() => {
      loadList()
    }, 0)
    return () => clearTimeout(handle)
  }, [loadList])

  useEffect(() => {
    const handle = setTimeout(() => {
      loadDetail(selectedId)
    }, 0)
    return () => clearTimeout(handle)
  }, [selectedId, loadDetail])

  useEffect(() => {
    const active =
      detail?.status === 'running' ||
      detail?.status === 'paused' ||
      detail?.status === 'rolling_back' ||
      list?.running_count > 0
    if (!active) return undefined
    const id = setInterval(() => {
      loadList()
      if (selectedId) loadDetail(selectedId)
    }, 1500)
    return () => clearInterval(id)
  }, [detail?.status, list?.running_count, loadList, loadDetail, selectedId])

  async function runAction(label, fn) {
    setBusy(true)
    setNotice(null)
    try {
      const result = await fn()
      setNotice({
        tone: result?.ok === false ? 'error' : 'success',
        title: label,
        message: result?.error || result?.message || result?.note || 'Done.',
      })
      await loadList()
      if (selectedId) await loadDetail(selectedId)
    } catch (err) {
      const detailMsg =
        typeof err?.detail === 'object' ? err.detail?.error || err.message : err?.message
      setNotice({ tone: 'error', title: label, message: detailMsg || 'Action failed.' })
    } finally {
      setBusy(false)
    }
  }

  function exportLog(fmt) {
    if (!selectedId) return
    const url = `${apiBase()}/api/logo-management/operations/${selectedId}/export?format=${fmt}`
    window.open(url, '_blank', 'noopener,noreferrer')
  }

  const items = list?.items || []
  const itemRows = detail?.items || []

  return (
    <div className="space-y-4">
      {notice ? <StatusBanner tone={notice.tone} message={`${notice.title}: ${notice.message}`} /> : null}
      <StatusBanner
        tone="warning"
        message={
          list?.sync_note ||
          'OneDrive/cloud sync may interfere with physical rename/move. Pause sync while jobs run.'
        }
      />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
        <Panel
          title="Operations"
          subtitle="Running and completed jobs from organize apply (and later import). Pause/resume/cancel at checkpoints."
          action={
            <ActionButton type="button" disabled={busy || loading} onClick={() => loadList()}>
              Refresh
            </ActionButton>
          }
        >
          <div className="mb-3 flex flex-wrap gap-2">
            <select
              className="rounded border border-rule bg-surface px-2 py-1.5 text-sm"
              value={status}
              onChange={(event) => {
                setStatus(event.target.value)
                setSelectedId(null)
              }}
            >
              <option value="">All statuses</option>
              <option value="active">Active</option>
              <option value="running">Running</option>
              <option value="paused">Paused</option>
              <option value="completed">Completed</option>
              <option value="failed">Failed</option>
              <option value="cancelled">Cancelled</option>
              <option value="rolled_back">Rolled back</option>
            </select>
            <PillBadge tone="warning" label="Running" value={String(list?.running_count ?? 0)} />
          </div>
          {loading && !list ? <LoadingState label="Loading operations…" /> : null}
          {error ? <ErrorState error={error} onRetry={loadList} /> : null}
          <ul className="max-h-[28rem] space-y-2 overflow-auto">
            {items.map((op) => (
              <li key={op.operation_id}>
                <button
                  type="button"
                  onClick={() => setSelectedId(op.operation_id)}
                  className={`w-full rounded border px-3 py-2 text-left text-sm transition ${
                    selectedId === op.operation_id
                      ? 'border-ink bg-surface'
                      : 'border-rule hover:border-ink/40'
                  }`}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <PillBadge
                      tone={OPERATION_STATUS_TONES[op.status] || 'default'}
                      label={op.status}
                    />
                    <span className="font-medium text-ink">{op.action_type}</span>
                    <span className="text-xs text-ink-faint">{op.created_at}</span>
                  </div>
                  <p className="mt-1 text-xs text-ink-muted">
                    {op.applied_count}/{op.total_items} applied
                    {op.failed_count ? ` · ${op.failed_count} failed` : ''}
                    {op.message ? ` — ${op.message}` : ''}
                  </p>
                  <div className="mt-2 h-1.5 overflow-hidden rounded bg-rule">
                    <div
                      className="h-full bg-ink/70"
                      style={{ width: `${Math.min(100, op.progress_pct || 0)}%` }}
                    />
                  </div>
                </button>
              </li>
            ))}
            {!loading && !items.length ? (
              <li className="text-sm text-ink-muted">
                No operations yet — Scan, Generate proposals, Apply, Import, Convert PNG, and duplicate deletes
                all write history here.
              </li>
            ) : null}
          </ul>
        </Panel>

        <Panel
          title="Operation detail"
          subtitle={detail ? detail.operation_id : 'Select an operation'}
          action={
            detail ? (
              <div className="flex flex-wrap gap-2">
                {detail.status === 'running' ? (
                  <>
                    <ActionButton
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        runAction('Pause', () =>
                          postJson(`/api/logo-management/operations/${detail.operation_id}/pause`),
                        )
                      }
                    >
                      Pause
                    </ActionButton>
                    <ActionButton
                      type="button"
                      tone="danger"
                      disabled={busy}
                      onClick={() =>
                        runAction('Cancel', () =>
                          postJson(`/api/logo-management/operations/${detail.operation_id}/cancel`),
                        )
                      }
                    >
                      Cancel
                    </ActionButton>
                  </>
                ) : null}
                {detail.status === 'paused' || detail.status === 'failed' || detail.status === 'cancelled' ? (
                  <ActionButton
                    type="button"
                    tone="accent"
                    disabled={busy}
                    onClick={() =>
                      runAction('Resume', () =>
                        postJson(`/api/logo-management/operations/${detail.operation_id}/resume`),
                      )
                    }
                  >
                    Resume
                  </ActionButton>
                ) : null}
                {(detail.failed_count > 0 || detail.item_counts?.blocked > 0) &&
                !['running', 'paused', 'pending', 'rolling_back'].includes(detail.status) ? (
                  <ActionButton
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      runAction('Retry failed', () =>
                        postJson(`/api/logo-management/operations/${detail.operation_id}/retry`),
                      )
                    }
                  >
                    Retry failed
                  </ActionButton>
                ) : null}
                <ActionButton
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    runAction('Reconcile', () =>
                      postJson(`/api/logo-management/operations/${detail.operation_id}/reconcile`),
                    )
                  }
                >
                  Reconcile
                </ActionButton>
                <ActionButton type="button" disabled={busy} onClick={() => exportLog('json')}>
                  Export JSON
                </ActionButton>
                <ActionButton type="button" disabled={busy} onClick={() => exportLog('csv')}>
                  Export CSV
                </ActionButton>
                {detail.reversible ? (
                  <ActionButton
                    type="button"
                    tone="danger"
                    disabled={busy || rollbackPreview?.safe === false}
                    onClick={async () => {
                      const ok = await requestConfirm({
                        title: 'Roll back operation?',
                        message:
                          `Roll back ${rollbackPreview?.items_to_reverse || detail.applied_count} item(s)? Aborts if FS/metadata no longer match after-state.`,
                        confirmLabel: 'Rollback',
                        tone: 'danger',
                      })
                      if (!ok) {
                        return
                      }
                      runAction('Rollback', () =>
                        postJson(`/api/logo-management/operations/${detail.operation_id}/rollback`),
                      )
                    }}
                  >
                    Rollback
                  </ActionButton>
                ) : null}
              </div>
            ) : null
          }
        >
          {!detail ? (
            <p className="text-sm text-ink-muted">Select an operation to inspect progress, errors, and rollback.</p>
          ) : (
            <div className="space-y-3">
              <div className="flex flex-wrap gap-2">
                <PillBadge
                  tone={OPERATION_STATUS_TONES[detail.status] || 'default'}
                  label={detail.status}
                />
                <PillBadge tone="default" label={detail.action_type} />
                <PillBadge
                  tone={detail.reversible ? 'success' : 'default'}
                  label={detail.reversible ? 'Rollback available' : 'Not reversible'}
                />
              </div>
              <p className="text-sm text-ink-muted">{detail.message || '—'}</p>
              {!detail.reversible && detail.not_reversible_reason ? (
                <StatusBanner tone="default" message={detail.not_reversible_reason} />
              ) : null}
              {rollbackPreview && !rollbackPreview.safe ? (
                <StatusBanner
                  tone="warning"
                  message={
                    rollbackPreview.message ||
                    `${rollbackPreview.conflict_count} conflict(s) block rollback — no silent overwrite.`
                  }
                />
              ) : null}
              {rollbackPreview?.safe ? (
                <StatusBanner
                  tone="success"
                  message={`Rollback safe for ${rollbackPreview.items_to_reverse} item(s).`}
                />
              ) : null}
              <div className="h-2 overflow-hidden rounded bg-rule">
                <div
                  className="h-full bg-ink/70"
                  style={{ width: `${Math.min(100, detail.progress_pct || 0)}%` }}
                />
              </div>
              <p className="text-xs text-ink-faint">
                Progress {detail.progress_current}/{detail.progress_total}
                {detail.resume_from != null ? ` · resume_from ${detail.resume_from}` : ''}
              </p>
              <ul className="max-h-80 space-y-2 overflow-auto text-sm">
                {itemRows.map((item) => (
                  <li key={item.item_id} className="rounded border border-rule px-2 py-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <PillBadge
                        tone={
                          item.status === 'applied'
                            ? 'success'
                            : item.status === 'failed' || item.status === 'blocked'
                              ? 'danger'
                              : 'default'
                        }
                        label={item.status}
                      />
                      <span className="font-mono text-xs text-ink">
                        {item.before_filename || '—'} → {item.after_filename || '—'}
                      </span>
                    </div>
                    {item.error ? <p className="mt-1 text-xs text-danger">{item.error}</p> : null}
                  </li>
                ))}
                {!itemRows.length ? (
                  <li className="text-ink-muted">No item rows recorded.</li>
                ) : null}
              </ul>
            </div>
          )}
        </Panel>
      </div>
      {confirmDialog}
    </div>
  )
}

function DuplicatesPanel() {
  const [queue, setQueue] = useState('exact') // exact | soft | variants
  const [reviewed, setReviewed] = useState('unreviewed')
  const [matchType, setMatchType] = useState('all')
  const [q, setQ] = useState('')
  const [qDraft, setQDraft] = useState('')
  const [list, setList] = useState(null)
  const [selectedId, setSelectedId] = useState(null)
  const [group, setGroup] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [busy, setBusy] = useState(false)
  const [canonicalId, setCanonicalId] = useState('')
  const [markOthers, setMarkOthers] = useState('duplicate')
  const [note, setNote] = useState('')
  const [deleteIds, setDeleteIds] = useState(() => new Set())
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [indexStatus, setIndexStatus] = useState(null)

  const isSoft = queue === 'soft'
  const isVariants = queue === 'variants'
  const listPath = isVariants
    ? '/api/logo-management/duplicates/variants'
    : isSoft
      ? '/api/logo-management/duplicates/soft'
      : '/api/logo-management/duplicates'
  const detailBase = listPath

  const loadIndexStatus = useCallback(async () => {
    try {
      const data = await getJson('/api/logo-management/duplicates/variants/index')
      setIndexStatus(data)
      return data
    } catch {
      return null
    }
  }, [])

  const loadList = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const params = new URLSearchParams()
      params.set('reviewed', reviewed)
      params.set('limit', '48')
      if (q.trim()) params.set('q', q.trim())
      if (isSoft && matchType !== 'all') params.set('match_type', matchType)
      const data = await getJson(`${listPath}?${params}`)
      setList(data)
      if (isVariants && data?.index) setIndexStatus(data.index)
      return data
    } catch (err) {
      setError(err)
      return null
    } finally {
      setLoading(false)
    }
  }, [reviewed, q, isSoft, isVariants, matchType, listPath])

  useEffect(() => {
    const handle = setTimeout(() => {
      loadList()
      if (isVariants) loadIndexStatus()
    }, 0)
    return () => clearTimeout(handle)
  }, [loadList, isVariants, loadIndexStatus])

  useEffect(() => {
    if (!isVariants) return undefined
    const jobRunning = indexStatus?.job?.running
    if (!jobRunning) return undefined
    const handle = setInterval(() => {
      loadIndexStatus().then((status) => {
        if (status && !status.job?.running) {
          loadList()
        }
      })
    }, 1500)
    return () => clearInterval(handle)
  }, [isVariants, indexStatus?.job?.running, loadIndexStatus, loadList])

  const [seenQueue, setSeenQueue] = useState(queue)
  if (seenQueue !== queue) {
    setSeenQueue(queue)
    setSelectedId(null)
    setGroup(null)
    setCanonicalId('')
    setNote('')
    setDeleteIds(new Set())
    setConfirmDelete(false)
    setList(null)
    setNotice(null)
    setError(null)
    setLoading(true)
  }

  async function handleBuildIndex({ force = false } = {}) {
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson('/api/logo-management/duplicates/variants/index', {
        download_clip: true,
        force_reembed: force,
        sync: false,
      })
      setIndexStatus(result.job ? { ...(indexStatus || {}), job: result.job } : result.status || indexStatus)
      setNotice({
        tone: 'success',
        message: result.message || 'Visual index build started.',
      })
      await loadIndexStatus()
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Could not start index build.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleCancelIndex() {
    setBusy(true)
    try {
      const result = await postJson('/api/logo-management/duplicates/variants/index/cancel', {})
      setIndexStatus((prev) => ({ ...(prev || {}), job: result.job }))
      setNotice({ tone: 'warning', message: 'Cancel requested for index build.' })
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Could not cancel index.' })
    } finally {
      setBusy(false)
    }
  }

  const [seenSelectedId, setSeenSelectedId] = useState(selectedId)
  if (seenSelectedId !== selectedId) {
    setSeenSelectedId(selectedId)
    setDeleteIds(new Set())
    setConfirmDelete(false)
    if (!selectedId) {
      setGroup(null)
      setCanonicalId('')
      setNote('')
    }
  }

  useEffect(() => {
    if (!selectedId) {
      return undefined
    }
    let cancelled = false
    getJson(`${detailBase}/${encodeURIComponent(selectedId)}`)
      .then((data) => {
        if (cancelled) return
        setGroup(data)
        setCanonicalId(data.canonical_asset_id || '')
        setMarkOthers(data.mark_others || 'duplicate')
        setNote(data.note || '')
      })
      .catch((err) => {
        if (!cancelled) {
          setNotice({ tone: 'error', message: err?.message || 'Failed to load group.' })
        }
      })
    return () => {
      cancelled = true
    }
  }, [selectedId, detailBase])

  async function handleSaveCanonical() {
    if (!selectedId || !canonicalId) return
    setBusy(true)
    setNotice(null)
    try {
      const result = await putJson(`${detailBase}/${encodeURIComponent(selectedId)}/canonical`, {
        canonical_asset_id: canonicalId,
        mark_others: markOthers,
        note: note.trim() || null,
      })
      setGroup(result.group)
      setNotice({
        tone: result.protected_warning ? 'warning' : 'success',
        message: result.message || 'Canonical saved (metadata only — no files deleted).',
      })
      await loadList()
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Could not save canonical.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleClear() {
    if (!selectedId) return
    setBusy(true)
    setNotice(null)
    try {
      const result = await deleteJson(`${detailBase}/${encodeURIComponent(selectedId)}/decision`)
      setGroup(result.group)
      setCanonicalId('')
      setNotice({ tone: 'success', message: 'Decision cleared. Files untouched.' })
      await loadList()
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Could not clear decision.' })
    } finally {
      setBusy(false)
    }
  }

  function toggleDeleteId(assetId) {
    setDeleteIds((prev) => {
      const next = new Set(prev)
      if (next.has(assetId)) next.delete(assetId)
      else next.add(assetId)
      return next
    })
  }

  async function handleDeleteSelected() {
    if (!selectedId || !deleteIds.size) return
    if (!confirmDelete) {
      setNotice({
        tone: 'warning',
        message: 'Check “I confirm delete” first. Selected copies move to trash (not Active/Historical).',
      })
      return
    }
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson(`${detailBase}/${encodeURIComponent(selectedId)}/delete`, {
        asset_ids: [...deleteIds],
        confirm: true,
        keep_canonical: true,
      })
      setGroup(result.group)
      setDeleteIds(new Set())
      setConfirmDelete(false)
      setNotice({
        tone: 'success',
        message: result.message || `Deleted ${result.files_deleted} duplicate(s) to trash.`,
      })
      const data = await loadList()
      if (result.group == null && data?.items?.length) {
        const first = data.items[0]
        setSelectedId(isSoft || isVariants ? first.group_id : first.content_hash)
      } else if (!result.group) {
        setSelectedId(null)
      }
    } catch (err) {
      setNotice({ tone: 'error', message: err?.message || 'Could not delete duplicates.' })
    } finally {
      setBusy(false)
    }
  }

  const counts = list?.counts || {}
  const protectedExtras =
    group?.members?.filter((m) => m.protected && m.asset_id !== canonicalId) || []
  const deletableMembers =
    group?.members?.filter(
      (m) => !m.protected && m.asset_id !== canonicalId && m.status !== 'Active' && m.status !== 'Historical',
    ) || []
  const queueLabel = isVariants ? 'visual variant' : isSoft ? 'soft-match' : 'exact-hash'

  if (loading && !list) {
    return (
      <LoadingState
        label={
          isVariants
            ? 'Loading visual variants…'
            : isSoft
              ? 'Loading soft matches…'
              : 'Loading exact duplicates…'
        }
      />
    )
  }
  if (error && !list) {
    return <ErrorState error={error} onRetry={loadList} />
  }

  return (
    <div className="space-y-6">
      <Panel
        title={isVariants ? 'Visual variants' : isSoft ? 'Soft matches' : 'Exact duplicates'}
        subtitle={
          isVariants
            ? 'Near-duplicates with different SHA-256, clustered by CLIP (or handcrafted fallback). Build the embed index first.'
            : isSoft
              ? 'New vs Active/Historical — same name, size+stem, or size with different SHA-256. Same protect/delete gates.'
              : 'Identical SHA-256 content. Pick a canonical, then delete the extras you do not need — never auto-delete.'
        }
        action={
          <div className="flex flex-wrap gap-2">
            <ActionButton
              type="button"
              tone={queue === 'exact' ? 'accent' : 'default'}
              disabled={busy}
              onClick={() => setQueue('exact')}
            >
              Exact hash
            </ActionButton>
            <ActionButton
              type="button"
              tone={isSoft ? 'accent' : 'default'}
              disabled={busy}
              onClick={() => setQueue('soft')}
            >
              Soft match
            </ActionButton>
            <ActionButton
              type="button"
              tone={isVariants ? 'accent' : 'default'}
              disabled={busy}
              onClick={() => setQueue('variants')}
            >
              Visual variants
            </ActionButton>
          </div>
        }
      >
        <div className="flex flex-wrap gap-2">
          {isVariants ? (
            <>
              <PillBadge tone="warning" label="Groups" value={String(counts.variant_groups ?? 0)} />
              <PillBadge
                tone="warning"
                label="Unreviewed"
                value={String(counts.variant_groups_unreviewed ?? 0)}
              />
              <PillBadge
                tone="success"
                label="Reviewed"
                value={String(counts.variant_groups_reviewed ?? 0)}
              />
              <PillBadge
                tone="accent"
                label="Backend"
                value={String(indexStatus?.backend || indexStatus?.index_backend || '—')}
              />
              <PillBadge
                tone="default"
                label="Embedded"
                value={String(indexStatus?.embedded_hashes ?? 0)}
              />
            </>
          ) : isSoft ? (
            <>
              <PillBadge tone="warning" label="Groups" value={String(counts.soft_match_groups ?? 0)} />
              <PillBadge
                tone="warning"
                label="Unreviewed"
                value={String(counts.soft_match_groups_unreviewed ?? 0)}
              />
              <PillBadge
                tone="success"
                label="Reviewed"
                value={String(counts.soft_match_groups_reviewed ?? 0)}
              />
              <PillBadge
                tone="accent"
                label="Exact name"
                value={String(counts.soft_match_by_type?.exact_name ?? 0)}
              />
              <PillBadge
                tone="accent"
                label="Size + stem"
                value={String(counts.soft_match_by_type?.size_stem ?? 0)}
              />
              <PillBadge
                tone="default"
                label="Same size"
                value={String(counts.soft_match_by_type?.same_size ?? 0)}
              />
            </>
          ) : (
            <>
              <PillBadge tone="warning" label="Groups" value={String(counts.duplicate_groups ?? 0)} />
              <PillBadge
                tone="warning"
                label="Unreviewed"
                value={String(counts.duplicate_groups_unreviewed ?? 0)}
              />
              <PillBadge
                tone="success"
                label="Reviewed"
                value={String(counts.duplicate_groups_reviewed ?? 0)}
              />
              <PillBadge tone="default" label="Extra copies" value={String(counts.duplicate_extras ?? 0)} />
              <PillBadge
                tone="accent"
                label="Visual variants"
                value={String(counts.variant_groups ?? 0)}
              />
            </>
          )}
        </div>
        <p className="mt-3 text-sm text-ink-muted">
          Select non-protected copies and delete so only the needed file remains. Deletes move to
          `.logo_management/_trash/duplicates/` and appear in Operations. Active/Historical stay protected.
        </p>
        {isVariants ? (
          <div className="mt-4 space-y-3 rounded border border-rule px-4 py-3">
            <p className="text-sm text-ink">
              {indexStatus?.message ||
                'Build an embed index over scanned library assets to find visually similar variants.'}
            </p>
            {indexStatus?.job?.running || indexStatus?.job?.message ? (
              <StatusBanner
                tone={indexStatus?.job?.running ? 'warning' : 'success'}
                message={
                  indexStatus?.job?.running
                    ? `${indexStatus.job.phase || 'building'}: ${indexStatus.job.message || 'Working…'}`
                    : indexStatus.job.message || 'Index idle'
                }
              />
            ) : null}
            <div className="flex flex-wrap gap-2">
              <ActionButton
                type="button"
                tone="accent"
                disabled={busy || indexStatus?.job?.running}
                onClick={() => handleBuildIndex({ force: false })}
              >
                {indexStatus?.job?.running ? 'Building…' : 'Build visual index'}
              </ActionButton>
              <ActionButton
                type="button"
                disabled={busy || indexStatus?.job?.running}
                onClick={() => handleBuildIndex({ force: true })}
              >
                Rebuild (re-embed)
              </ActionButton>
              {indexStatus?.job?.running ? (
                <ActionButton type="button" disabled={busy} onClick={handleCancelIndex}>
                  Cancel build
                </ActionButton>
              ) : null}
            </div>
          </div>
        ) : null}
      </Panel>

      {notice ? <StatusBanner tone={notice.tone} message={notice.message} /> : null}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
        <Panel
          title="Groups"
          subtitle={`${list?.total ?? 0} matching ${queueLabel} groups`}
          action={
            <div className="flex flex-wrap gap-2">
              <select
                className="rounded border border-rule bg-surface px-2 py-1.5 text-sm text-ink"
                value={reviewed}
                onChange={(event) => setReviewed(event.target.value)}
              >
                <option value="unreviewed">Unreviewed</option>
                <option value="reviewed">Reviewed</option>
                <option value="all">All</option>
              </select>
              {isSoft ? (
                <select
                  className="rounded border border-rule bg-surface px-2 py-1.5 text-sm text-ink"
                  value={matchType}
                  onChange={(event) => setMatchType(event.target.value)}
                >
                  <option value="all">All types</option>
                  <option value="exact_name">Exact name</option>
                  <option value="size_stem">Size + stem</option>
                  <option value="same_size">Same size</option>
                </select>
              ) : null}
              <input
                className="min-w-[8rem] rounded border border-rule bg-surface px-2 py-1.5 text-sm text-ink"
                value={qDraft}
                onChange={(event) => setQDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') setQ(qDraft)
                }}
                placeholder="Search…"
              />
              <ActionButton type="button" disabled={busy} onClick={() => setQ(qDraft)}>
                Search
              </ActionButton>
            </div>
          }
        >
          {(list?.items || []).length ? (
            <ul className="space-y-2">
              {list.items.map((item) => {
                const itemId = isSoft || isVariants ? item.group_id : item.content_hash
                return (
                  <li key={itemId}>
                    <button
                      type="button"
                      onClick={() => setSelectedId(itemId)}
                      className={`flex w-full items-center gap-3 rounded border px-3 py-2 text-left transition ${
                        selectedId === itemId
                          ? 'border-ink bg-surface'
                          : 'border-rule hover:border-ink/40'
                      }`}
                    >
                      <div className="logo-thumb-checker flex h-12 w-12 shrink-0 items-center justify-center rounded border border-rule">
                        {item.has_thumbnail && item.preview_asset_id ? (
                          <img
                            src={thumbUrl(item.preview_asset_id)}
                            alt=""
                            className="max-h-full max-w-full object-contain"
                          />
                        ) : null}
                      </div>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium text-ink">
                          {item.sample_filename || String(itemId).slice(0, 12)}
                        </p>
                        <p className="truncate text-xs text-ink-faint">
                          {isVariants
                            ? `${item.member_count} files · ${item.member_hash_count || 0} hashes · sim ${item.max_similarity ?? '—'}`
                            : isSoft
                              ? `${item.member_count} files · ${item.match_type_label || item.match_type} · ${item.new_count || 0} New / ${item.library_count || 0} library`
                              : `${item.member_count} copies · ${String(item.content_hash).slice(0, 12)}…`}
                        </p>
                      </div>
                      <div className="flex shrink-0 flex-col items-end gap-1">
                        {item.reviewed ? (
                          <PillBadge tone="success" value="Reviewed" />
                        ) : (
                          <PillBadge tone="warning" value="Open" />
                        )}
                        {item.protected_count > 0 ? (
                          <PillBadge tone="accent" value={`${item.protected_count} protected`} />
                        ) : null}
                      </div>
                    </button>
                  </li>
                )
              })}
            </ul>
          ) : (
            <p className="text-sm text-ink-muted">
              {isVariants
                ? 'No visual variant groups yet. Build the embed index above after a repository scan.'
                : isSoft
                  ? 'No soft-match groups in this filter. Soft matches need New assets that collide with Active/Historical by name, size+stem, or size (hash differs).'
                  : 'No exact-hash groups in this filter. Run a repository scan if the inventory is empty.'}
            </p>
          )}
        </Panel>

        <div className="space-y-4">
          {group ? (
            <>
              <Panel
                title="Group detail"
                subtitle={`${group.member_count} files · ${group.kind_label}`}
              >
                {isVariants ? (
                  <div className="mb-4 flex flex-wrap gap-2">
                    {(group.members || []).slice(0, 8).map((member) => (
                      <div
                        key={`thumb-${member.asset_id}`}
                        className="logo-thumb-checker flex h-20 w-20 items-center justify-center rounded border border-rule"
                        title={member.filename}
                      >
                        {member.has_thumbnail ? (
                          <img
                            src={thumbUrl(member.asset_id)}
                            alt=""
                            className="max-h-full max-w-full object-contain"
                          />
                        ) : (
                          <span className="text-[10px] text-ink-faint">No thumb</span>
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="logo-thumb-checker mb-4 flex h-28 w-28 items-center justify-center rounded border border-rule">
                    {group.members?.[0]?.has_thumbnail ? (
                      <img
                        src={thumbUrl(group.members[0].asset_id)}
                        alt=""
                        className="max-h-full max-w-full object-contain"
                      />
                    ) : (
                      <span className="text-xs text-ink-faint">No thumb</span>
                    )}
                  </div>
                )}
                <p className="font-mono text-xs text-ink-faint break-all">
                  {isVariants
                    ? `group ${group.group_id} · sim ${group.max_similarity ?? '—'} · ${group.member_hash_count || 0} hashes`
                    : isSoft
                      ? `${group.match_type_label || group.match_type} · ${group.group_key}`
                      : group.content_hash}
                </p>
                <StatusBanner
                  tone="warning"
                  message="Canonical picks are metadata-only. Deleting selected extras is explicit — files move to trash, never auto-delete."
                />
                {group.has_protected_extras || protectedExtras.length ? (
                  <div className="mt-3">
                    <StatusBanner
                      tone="warning"
                      message={`${protectedExtras.length || group.protected_count} Active/Historical extra(s) in this group — they cannot be deleted here.`}
                    />
                  </div>
                ) : null}

                <ul className="mt-4 space-y-2">
                  {group.members.map((member) => {
                    const canDelete =
                      !member.protected &&
                      member.asset_id !== canonicalId &&
                      member.status !== 'Active' &&
                      member.status !== 'Historical'
                    return (
                      <li
                        key={member.asset_id}
                        className={`rounded border px-3 py-2 ${
                          canonicalId === member.asset_id ? 'border-ink bg-surface' : 'border-rule'
                        }`}
                      >
                        <div className="flex items-start gap-4">
                          <label className="flex min-w-0 flex-1 cursor-pointer items-start gap-4">
                            <input
                              type="radio"
                              className={`${XL_RADIO_CLASS} mt-1`}
                              name="canonical"
                              checked={canonicalId === member.asset_id}
                              onChange={() => setCanonicalId(member.asset_id)}
                            />
                            <div className="min-w-0 flex-1">
                              <div className="flex flex-wrap items-center gap-2">
                                <p className="truncate text-sm font-medium text-ink">{member.filename}</p>
                                <PillBadge
                                  tone={STATUS_TONES[member.status] || 'default'}
                                  value={member.status}
                                />
                                {member.protected ? <PillBadge tone="accent" value="Protected" /> : null}
                                {member.is_library ? <PillBadge tone="default" value="Library" /> : null}
                                {member.is_new ? <PillBadge tone="warning" value="New" /> : null}
                                {member.role ? <PillBadge tone="default" value={member.role} /> : null}
                              </div>
                              <p className="mt-1 truncate text-xs text-ink-faint">{member.path}</p>
                              <p className="truncate text-xs text-ink-faint">
                                {member.repository}
                                {member.folder_tag ? ` · ${member.folder_tag}` : ''}
                                {member.width && member.height
                                  ? ` · ${member.width}×${member.height}`
                                  : ''}
                                {member.size_bytes != null ? ` · ${member.size_bytes} B` : ''}
                              </p>
                              {(member.categories || []).length ? (
                                <p className="mt-1 text-xs text-ink-muted">
                                  Categories: {member.categories.map((c) => c.name).join(', ')}
                                </p>
                              ) : null}
                            </div>
                          </label>
                          {canDelete ? (
                            <label className="flex shrink-0 items-center gap-3 text-sm font-medium text-ink">
                              <input
                                type="checkbox"
                                className={XL_CHECKBOX_CLASS}
                                checked={deleteIds.has(member.asset_id)}
                                onChange={() => toggleDeleteId(member.asset_id)}
                              />
                              Delete
                            </label>
                          ) : null}
                        </div>
                      </li>
                    )
                  })}
                </ul>

                <div className="mt-4 space-y-3 border-t border-rule pt-3">
                  <label className="block text-sm text-ink">
                    Mark extras as
                    <select
                      className="mt-1 w-full rounded border border-rule bg-surface px-2 py-2 text-sm"
                      value={markOthers}
                      onChange={(event) => setMarkOthers(event.target.value)}
                    >
                      <option value="duplicate">Duplicate of canonical (metadata link)</option>
                      <option value="excluded">Excluded status (non-protected only)</option>
                      <option value="none">Canonical only (no extra roles)</option>
                    </select>
                  </label>
                  <label className="block text-sm text-ink">
                    Note
                    <input
                      className="mt-1 w-full rounded border border-rule bg-surface px-3 py-2 text-sm"
                      value={note}
                      onChange={(event) => setNote(event.target.value)}
                      placeholder="Optional reviewer note"
                    />
                  </label>
                  <div className="flex flex-wrap gap-2">
                    <ActionButton
                      type="button"
                      tone="accent"
                      disabled={busy || !canonicalId}
                      onClick={handleSaveCanonical}
                    >
                      {busy ? 'Saving…' : 'Save canonical'}
                    </ActionButton>
                    {group.reviewed ? (
                      <ActionButton type="button" disabled={busy} onClick={handleClear}>
                        Clear decision
                      </ActionButton>
                    ) : null}
                  </div>
                  <div className="mt-4 space-y-3 rounded border border-danger/40 bg-danger-soft/30 px-4 py-4">
                    <p className="text-base font-semibold text-ink">
                      Delete selected duplicates ({deleteIds.size})
                    </p>
                    <p className="text-sm text-ink-muted">
                      {deletableMembers.length} deletable extras in this group. Files move to trash; logged in
                      Operations.
                    </p>
                    <label className="flex items-center gap-3 text-base text-ink">
                      <input
                        className={XL_CHECKBOX_CLASS}
                        type="checkbox"
                        checked={confirmDelete}
                        onChange={(event) => setConfirmDelete(event.target.checked)}
                      />
                      I confirm delete of the checked copies
                    </label>
                    <ActionButton
                      type="button"
                      size="xl"
                      tone="danger"
                      className="w-full"
                      disabled={busy || !deleteIds.size}
                      onClick={handleDeleteSelected}
                    >
                      {busy ? 'Deleting…' : 'Delete selected'}
                    </ActionButton>
                  </div>
                </div>
              </Panel>
            </>
          ) : (
            <Panel
              title="Group detail"
              subtitle={
                isVariants
                  ? 'Select a visual variant group.'
                  : isSoft
                    ? 'Select a soft-match group.'
                    : 'Select an exact-hash group.'
              }
            >
              <p className="text-sm text-ink-muted">
                {isVariants
                  ? 'Near-duplicates show every image side by side. Pick a canonical, mark variants, then delete unneeded non-protected copies.'
                  : isSoft
                    ? 'Review New assets that collide with library logos by name, size+stem, or size. Keep Active/Historical; delete unneeded New copies.'
                    : 'Byte-identical copies share one thumbnail. Pick which path is canonical, then delete the extras you do not need.'}
              </p>
            </Panel>
          )}
        </div>
      </div>
    </div>
  )
}

function SettingsPanel({ overview, onReloadOverview }) {
  const initial = overview?.settings || {}
  const [libraryRoot, setLibraryRoot] = useState(initial.new_library_root || overview?.new_library_root || '')
  const [watchPath, setWatchPath] = useState(initial.convert?.default_watch_path || '')
  const [outputDir, setOutputDir] = useState(initial.convert?.default_output_dir || '')
  const [removeBg, setRemoveBg] = useState(Boolean(initial.convert?.remove_background))
  const [deleteOriginal, setDeleteOriginal] = useState(Boolean(initial.convert?.delete_original))
  const [llmRefineEnabled, setLlmRefineEnabled] = useState(
    Boolean(initial.llm_refine?.enabled ?? overview?.organize_assist?.llm_refine_enabled)
  )
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const [settingsPayload, setSettingsPayload] = useState(null)

  const syncFromServer = useCallback(async () => {
    const data = await getJson('/api/logo-management/settings')
    setSettingsPayload(data)
    const next = data?.settings || {}
    setLibraryRoot(next.new_library_root || '')
    setWatchPath(next.convert?.default_watch_path || '')
    setOutputDir(next.convert?.default_output_dir || '')
    setRemoveBg(Boolean(next.convert?.remove_background))
    setDeleteOriginal(Boolean(next.convert?.delete_original))
    setLlmRefineEnabled(Boolean(next.llm_refine?.enabled))
    return data
  }, [])

  useEffect(() => {
    let cancelled = false
    const handle = setTimeout(() => {
      syncFromServer().catch((err) => {
        if (!cancelled) {
          setNotice({
            tone: 'error',
            title: 'Settings load failed',
            message: err?.message || 'Could not load Logo Management settings.',
          })
        }
      })
    }, 0)
    return () => {
      cancelled = true
      clearTimeout(handle)
    }
  }, [syncFromServer])

  async function handleSave() {
    setBusy(true)
    setNotice(null)
    try {
      const data = await putJson('/api/logo-management/settings', {
        new_library_root: libraryRoot.trim(),
        convert: {
          remove_background: removeBg,
          delete_original: deleteOriginal,
          default_watch_path: watchPath.trim(),
          default_output_dir: outputDir.trim(),
        },
        llm_refine: {
          enabled: llmRefineEnabled,
        },
      })
      setSettingsPayload(data)
      const next = data?.settings || {}
      setLibraryRoot(next.new_library_root || '')
      setWatchPath(next.convert?.default_watch_path || '')
      setOutputDir(next.convert?.default_output_dir || '')
      setRemoveBg(Boolean(next.convert?.remove_background))
      setDeleteOriginal(Boolean(next.convert?.delete_original))
      setLlmRefineEnabled(Boolean(next.llm_refine?.enabled))
      setNotice({
        tone: 'success',
        title: 'Settings saved',
        message: 'Library root, convert defaults, and LLM refine flag are stored in the Logo Management metadata DB.',
      })
      if (onReloadOverview) await onReloadOverview()
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Save failed',
        message: err?.message || 'Could not save settings.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handleReset() {
    setBusy(true)
    setNotice(null)
    try {
      const data = await postJson('/api/logo-management/settings/reset', {})
      setSettingsPayload(data)
      const next = data?.settings || {}
      setLibraryRoot(next.new_library_root || '')
      setWatchPath(next.convert?.default_watch_path || '')
      setOutputDir(next.convert?.default_output_dir || '')
      setRemoveBg(Boolean(next.convert?.remove_background))
      setDeleteOriginal(Boolean(next.convert?.delete_original))
      setLlmRefineEnabled(Boolean(next.llm_refine?.enabled))
      setNotice({
        tone: 'success',
        title: 'Settings reset',
        message: 'Restored env-backed defaults (OOTP_LOGO_LIBRARY_ROOT / OOTP_LOGO_LLM_REFINE).',
      })
      if (onReloadOverview) await onReloadOverview()
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Reset failed',
        message: err?.message || 'Could not reset settings.',
      })
    } finally {
      setBusy(false)
    }
  }

  const source = settingsPayload?.settings?.source || overview?.settings?.source || 'env'
  const stagingPreview = settingsPayload?.staging_preview

  return (
    <div className="space-y-6">
      <Panel
        title="Library roots"
        subtitle="Set the unsorted / new logos root without editing env only. Env remains the bootstrap default after Reset."
        action={
          <div className="flex flex-wrap gap-2">
            <ActionButton type="button" tone="accent" disabled={busy} onClick={handleSave}>
              {busy ? 'Saving…' : 'Save settings'}
            </ActionButton>
            <ActionButton type="button" tone="default" disabled={busy} onClick={handleReset}>
              Reset to env
            </ActionButton>
          </div>
        }
      >
        {notice ? <StatusBanner tone={notice.tone} message={`${notice.title}: ${notice.message}`} /> : null}
        <label className="mt-4 block text-sm text-ink">
          New library root (LOGO_LIBRARY_ROOT)
          <input
            type="text"
            className="mt-1 w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-sm text-ink"
            value={libraryRoot}
            onChange={(e) => setLibraryRoot(e.target.value)}
            placeholder="C:\path\to\logos"
          />
        </label>
        <p className="mt-2 text-xs text-ink-faint">
          Source: <span className="text-ink">{source}</span>
          {' · '}Env bootstrap:{' '}
          <code className="text-ink">
            {settingsPayload?.settings?.env_new_library_root || overview?.settings?.env_new_library_root || '—'}
          </code>
        </p>
        <p className="mt-1 text-xs text-ink-faint">
          Game logos (read-only):{' '}
          <code className="text-ink">{overview?.game_logos_dir || settingsPayload?.settings?.game_logos_dir}</code>
        </p>
        {libraryRoot ? (
          <p className="mt-2 text-sm text-ink-muted">
            Path {settingsPayload?.settings?.new_library_available || overview?.new_library_available
              ? 'exists'
              : 'not found on disk'}{' '}
            — scan/import use this root after save.
          </p>
        ) : null}
      </Panel>

      <Panel
        title="Convert defaults"
        subtitle="Defaults for Convert / watch. rembg stays optional; delete-original stays off unless you opt in."
      >
        <label className="block text-sm text-ink">
          Default convert watch path
          <input
            type="text"
            className="mt-1 w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-sm text-ink"
            value={watchPath}
            onChange={(e) => setWatchPath(e.target.value)}
            placeholder="…\zzz toBePNGed"
          />
        </label>
        <label className="mt-3 block text-sm text-ink">
          Default output dir (optional — empty = same as watch/source)
          <input
            type="text"
            className="mt-1 w-full rounded border border-rule bg-surface px-3 py-2 font-mono text-sm text-ink"
            value={outputDir}
            onChange={(e) => setOutputDir(e.target.value)}
            placeholder="Leave blank to write beside sources"
          />
        </label>
        <label className="mt-4 flex items-center gap-3 text-sm text-ink">
          <input
            type="checkbox"
            className={XL_CHECKBOX_CLASS}
            checked={removeBg}
            onChange={(e) => setRemoveBg(e.target.checked)}
          />
          Default: remove background (rembg) when converting
        </label>
        <label className="mt-3 flex items-center gap-3 text-sm text-ink">
          <input
            type="checkbox"
            className={XL_CHECKBOX_CLASS}
            checked={deleteOriginal}
            onChange={(e) => setDeleteOriginal(e.target.checked)}
          />
          Default: delete originals after convert (audited via Operations)
        </label>
        {stagingPreview ? (
          <div className="mt-4 flex flex-wrap gap-2">
            <PillBadge
              tone="warning"
              label="Pending convert (queue)"
              value={String(stagingPreview.pending_convert ?? 0)}
            />
            <PillBadge
              tone={stagingPreview.convert_queue_exists ? 'success' : 'default'}
              label={stagingPreview.convert_queue_exists ? 'Queue folder found' : 'Queue folder missing'}
            />
          </div>
        ) : null}
      </Panel>

      <Panel
        title="Optional LLM refine"
        subtitle="SIM-542: feature flag default OFF. Refine runs in-game with local CLIP text+vision. No cloud API key."
      >
        <label className="flex items-center gap-3 text-sm text-ink">
          <input
            type="checkbox"
            className={XL_CHECKBOX_CLASS}
            checked={llmRefineEnabled}
            onChange={(e) => setLlmRefineEnabled(e.target.checked)}
          />
          Enable local CLIP refine feature flag
        </label>
        <p className="mt-2 text-xs text-ink-faint">
          Local CLIP:{' '}
          {settingsPayload?.settings?.llm_refine?.local_ready ||
          overview?.organize_assist?.llm_local_ready
            ? 'ready'
            : 'downloads on first refine'}
          {' · '}
          Model:{' '}
          <code className="text-ink">
            {settingsPayload?.settings?.llm_refine?.model ||
              overview?.organize_assist?.llm_model ||
              'clip-vit-base-patch32'}
          </code>
        </p>
      </Panel>
    </div>
  )
}

function LogoManagement() {
  const [visualAssist, setVisualAssist] = useState(true)
  const [llmRefine, setLlmRefine] = useState(false)
  const [section, setSection] = useState('overview')
  const [overview, setOverview] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)

  const reloadOverview = useCallback(async () => {
    setError(null)
    try {
      const data = await getJson('/api/logo-management/overview')
      setOverview(data)
      return data
    } catch (err) {
      setError(err)
      return null
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    const handle = setTimeout(() => {
      reloadOverview()
    }, 0)
    return () => clearTimeout(handle)
  }, [reloadOverview])

  useEffect(() => {
    const opsRunning =
      overview?.operations_running?.running || overview?.apply_job?.running
    if (
      !overview?.scan?.running &&
      !overview?.proposal_job?.running &&
      !overview?.import_job?.running &&
      !opsRunning
    ) {
      return undefined
    }
    const id = setInterval(() => {
      reloadOverview()
    }, 1500)
    return () => clearInterval(id)
  }, [
    overview?.scan?.running,
    overview?.proposal_job?.running,
    overview?.import_job?.running,
    overview?.operations_running?.running,
    overview?.apply_job?.running,
    reloadOverview,
  ])

  async function handleScan() {
    setBusy(true)
    setNotice(null)
    try {
      await postJson('/api/logo-management/scan')
      setNotice({
        tone: 'success',
        title: 'Scan started',
        message:
          'Incremental read-only inventory — unchanged path/size/mtime files are skipped. Writes Operations history.',
      })
      await reloadOverview()
    } catch (err) {
      setNotice({ tone: 'error', title: 'Scan failed', message: err?.message || 'Could not start scan.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleCancel() {
    setBusy(true)
    try {
      await postJson('/api/logo-management/scan/cancel')
      await reloadOverview()
    } catch (err) {
      setNotice({ tone: 'error', title: 'Cancel failed', message: err?.message || 'Could not cancel.' })
    } finally {
      setBusy(false)
    }
  }

  async function handleGenerateProposals() {
    setBusy(true)
    setNotice(null)
    try {
      await postJson('/api/logo-management/proposals/generate', {
        status: 'New',
        include_protected: false,
        visual_assist: visualAssist,
        llm_refine: Boolean(llmRefine && visualAssist),
      })
      setNotice({
        tone: 'success',
        title: 'Proposal generation started',
        message: visualAssist
          ? llmRefine
            ? 'CLIP/OCR assist with optional LLM refine for low-confidence rows — edit/approve in Organize. No renames until Apply.'
            : 'Suggestions with optional CLIP/OCR assist — edit/approve in Organize. No renames until Apply.'
          : 'Heuristic/naming suggestions for New logos — no renames or moves.',
      })
      await reloadOverview()
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Generation failed',
        message: err?.message || 'Could not start proposal generation.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handleCancelProposals() {
    setBusy(true)
    try {
      await postJson('/api/logo-management/proposals/generate/cancel')
      await reloadOverview()
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Cancel failed',
        message: err?.message || 'Could not cancel proposal generation.',
      })
    } finally {
      setBusy(false)
    }
  }

  async function handleRebuildFolderIndex() {
    setBusy(true)
    setNotice(null)
    try {
      const result = await postJson('/api/logo-management/folder-index', {
        incremental: true,
        force_reembed: false,
        download_clip: false,
      })
      setNotice({
        tone: 'success',
        title: 'Folder vote index rebuild started',
        message:
          result?.job?.message ||
          'Incremental rebuild embeds only new or changed labeled logos. Suggestions then use nearest-neighbour votes.',
      })
      await reloadOverview()
    } catch (err) {
      setNotice({
        tone: 'error',
        title: 'Folder index rebuild failed',
        message: err?.message || 'Could not rebuild the folder vote index.',
      })
    } finally {
      setBusy(false)
    }
  }

  if (loading && !overview) {
    return <LoadingState label="Loading Logo Management…" />
  }
  if (error && !overview) {
    return <ErrorState error={error} onRetry={reloadOverview} />
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Settings"
        title="Logo Management"
        subtitle="Inventory, Folder Manager, Organize review, Import/toPNG, and Operations history."
        meta={[
          { label: 'Assets', value: String(overview?.total_assets ?? 0) },
          {
            label: 'Pending convert',
            value: String(overview?.pending_convert ?? overview?.staging?.pending_convert ?? 0),
            tone: 'warning',
          },
          {
            label: 'Pending organize',
            value: String(overview?.pending_organize ?? overview?.pending_review ?? 0),
            tone: 'warning',
          },
          {
            label: 'Unreviewed dupes',
            value: String(overview?.unreviewed_duplicates ?? overview?.duplicate_groups_unreviewed ?? 0),
            tone: 'warning',
          },
          { label: 'Ready to apply', value: String(overview?.ready_to_apply ?? 0), tone: 'success' },
        ]}
      />

      {notice ? <StatusBanner tone={notice.tone} message={`${notice.title}: ${notice.message}`} /> : null}

      <div className="flex flex-wrap gap-2 border-b border-rule pb-3">
        {SECTIONS.map((item) => {
          const ready =
            overview?.sections?.find((row) => row.id === item.id)?.ready ??
            (item.id === 'overview' || item.id === 'browse')
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setSection(item.id)}
              className={`rounded px-3 py-1.5 text-sm font-medium transition ${
                section === item.id
                  ? 'bg-ink text-surface'
                  : ready
                    ? 'text-ink hover:bg-surface'
                    : 'text-ink-faint hover:bg-surface/50'
              }`}
            >
              {item.label}
              {!ready ? <span className="ml-1 text-[10px] uppercase tracking-wide">soon</span> : null}
            </button>
          )
        })}
      </div>

      {section === 'overview' ? (
        <OverviewPanel
          overview={overview}
          onScan={handleScan}
          onCancel={handleCancel}
          onGenerateProposals={handleGenerateProposals}
          onCancelProposals={handleCancelProposals}
          onRebuildFolderIndex={handleRebuildFolderIndex}
          busy={busy}
          visualAssist={visualAssist}
          onVisualAssistChange={setVisualAssist}
          llmRefine={llmRefine}
          onLlmRefineChange={setLlmRefine}
          onOpenSettings={() => setSection('settings')}
        />
      ) : null}
      {section === 'browse' ? <BrowsePanel /> : null}
      {section === 'organize' ? <OrganizePanel /> : null}
      {section === 'folders' ? <FolderManagerPanel /> : null}
      {section === 'import' ? (
        <ImportPanel overview={overview} onReloadOverview={reloadOverview} />
      ) : null}
      {section === 'duplicates' ? <DuplicatesPanel /> : null}
      {section === 'operations' ? <OperationsPanel /> : null}
      {section === 'settings' ? (
        <SettingsPanel overview={overview} onReloadOverview={reloadOverview} />
      ) : null}
    </div>
  )
}

export default LogoManagement
