/*
 * FILE GUIDE — DeleteLeagueButton.jsx
 * What this is: Confirm-and-delete control for one league (SIM-323).
 * What the user sees: Delete on Edit League, and a compact Delete on the league directory.
 *   The dialog names the league, counts teams, games, and playoff events, and lets the
 *   commissioner keep franchises (default) or dissolve clubs into free agency.
 * API endpoints: GET /api/leagues/:id/delete-preview, DELETE /api/leagues/:id
 */
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { AuthoringDialog } from './AuthoringKit.jsx'
import { authoringChromeClass } from '../lib/authoringChrome.js'
import { clearJsonCache, deleteJson, getJson, refreshAfterSim, useApiAction } from '../lib/api.js'

const RELATED_CACHE_PREFIXES = [
  '/api/leagues',
  '/api/teams',
  '/api/players',
  '/api/tournaments',
  '/api/games',
  '/api/standings',
  '/api/calendar',
]

/**
 * Delete control. Default confirm keeps franchises. Dissolve is an explicit choice.
 */
function DeleteLeagueButton({ leagueId, compact = false, onDeleted }) {
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [preview, setPreview] = useState(null)
  const [previewError, setPreviewError] = useState(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [choice, setChoice] = useState('keep')
  const deleteAction = useApiAction((id, dissolve) =>
    deleteJson(`/api/leagues/${id}${dissolve ? '?dissolve_clubs=true' : ''}`),
  )

  async function openDialog(event) {
    event.preventDefault()
    event.stopPropagation()
    setChoice('keep')
    setPreview(null)
    setPreviewError(null)
    setOpen(true)
    setPreviewLoading(true)
    try {
      const payload = await getJson(`/api/leagues/${leagueId}/delete-preview`)
      setPreview(payload)
    } catch (error) {
      setPreviewError(error)
    } finally {
      setPreviewLoading(false)
    }
  }

  function closeDialog() {
    if (deleteAction.loading) {
      return
    }
    setOpen(false)
  }

  async function confirmDelete() {
    if (!preview?.can_delete || deleteAction.loading) {
      return
    }
    try {
      await deleteAction.execute(leagueId, choice === 'dissolve')
      RELATED_CACHE_PREFIXES.forEach((prefix) => clearJsonCache(prefix))
      refreshAfterSim()
      setOpen(false)
      onDeleted?.()
      navigate('/leagues')
    } catch {
      // deleteAction.error renders in the dialog
    }
  }

  const blocked = Boolean(preview && !preview.can_delete)
  const confirmLabel =
    choice === 'dissolve' ? 'Delete league and dissolve clubs' : 'Delete league, keep franchises'

  return (
    <>
      <button
        type="button"
        onClick={openDialog}
        className={
          compact
            ? authoringChromeClass(
                'delete',
                'px-2 py-1 text-[10px] tracking-[0.16em]',
              )
            : authoringChromeClass('delete')
        }
      >
        {compact ? 'Delete' : 'Delete league'}
      </button>

      <AuthoringDialog
        open={open}
        title={preview?.name ? `Delete ${preview.name}?` : 'Delete league?'}
        message={
          blocked
            ? preview.blocked_reason
            : 'This removes the league, its subleagues and divisions, schedule, games, playoff events, and promotion/relegation rules that use it. This cannot be undone.'
        }
        wide
      >
        {previewLoading ? <p className="text-sm text-ink-muted">Checking what this delete will remove...</p> : null}
        {previewError ? (
          <p className="text-sm text-danger">{previewError.message || 'Could not load delete details.'}</p>
        ) : null}
        {preview && !blocked ? (
          <div className="space-y-4">
            <dl className="grid grid-cols-3 gap-3 text-sm">
              <div className="border border-rule bg-paper-deep px-3 py-2">
                <dt className="text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-faint">Teams</dt>
                <dd className="mt-1 text-base font-semibold text-ink">{preview.team_count}</dd>
              </div>
              <div className="border border-rule bg-paper-deep px-3 py-2">
                <dt className="text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-faint">Games</dt>
                <dd className="mt-1 text-base font-semibold text-ink">{preview.game_count}</dd>
              </div>
              <div className="border border-rule bg-paper-deep px-3 py-2">
                <dt className="text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-faint">Playoff events</dt>
                <dd className="mt-1 text-base font-semibold text-ink">{preview.playoff_count}</dd>
              </div>
            </dl>
            <fieldset className="space-y-2">
              <legend className="text-xs font-semibold uppercase tracking-[0.16em] text-ink-faint">
                What happens to the clubs
              </legend>
              <label className="flex items-start gap-2 text-sm text-ink">
                <input
                  type="radio"
                  name={`delete-league-${leagueId}`}
                  value="keep"
                  checked={choice === 'keep'}
                  onChange={() => setChoice('keep')}
                  className="mt-1"
                />
                <span>
                  <span className="font-semibold">Keep franchises</span>
                  <span className="text-ink-muted"> (default). Clubs stay in the world with no league. Players stay on those clubs.</span>
                </span>
              </label>
              <label className="flex items-start gap-2 text-sm text-ink">
                <input
                  type="radio"
                  name={`delete-league-${leagueId}`}
                  value="dissolve"
                  checked={choice === 'dissolve'}
                  onChange={() => setChoice('dissolve')}
                  className="mt-1"
                />
                <span>
                  <span className="font-semibold">Dissolve clubs into free agency</span>
                  <span className="text-ink-muted">. Same competition wipe, and send their players to free agency.</span>
                </span>
              </label>
            </fieldset>
          </div>
        ) : null}
        {deleteAction.error ? (
          <p className="mt-3 text-sm text-danger">{deleteAction.error.message || 'Delete failed.'}</p>
        ) : null}
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <button
            type="button"
            onClick={closeDialog}
            disabled={deleteAction.loading}
            className="inline-flex border border-rule bg-paper-raised px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink transition hover:border-rule-strong hover:bg-paper-deep disabled:opacity-50"
          >
            {blocked ? 'Close' : 'Cancel'}
          </button>
          {preview?.can_delete ? (
            <button
              type="button"
              onClick={confirmDelete}
              disabled={deleteAction.loading || previewLoading}
              className="inline-flex border border-danger/40 bg-danger-soft px-3 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-danger transition hover:border-danger disabled:opacity-50"
            >
              {deleteAction.loading ? 'Deleting…' : confirmLabel}
            </button>
          ) : null}
        </div>
      </AuthoringDialog>
    </>
  )
}

export default DeleteLeagueButton
