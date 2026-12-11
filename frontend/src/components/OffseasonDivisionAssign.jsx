/*
 * FILE GUIDE — OffseasonDivisionAssign.jsx
 * What this is: Commissioner picks for clubs that need a division during promo/rel.
 * What the user sees: Rows with a division dropdown; picks apply with Confirm offseason.
 * API endpoints: none directly — parent posts on /api/sim/offseason-confirm
 */
import { useEffect } from 'react'

import { Field, SelectInput } from './AuthoringKit.jsx'

/**
 * Collect destination divisions for pending movers and existing orphans.
 * Parent holds drafts and sends them on offseason confirm.
 */
export default function OffseasonDivisionAssign({
  rows = [],
  drafts = {},
  onDraftChange,
}) {
  useEffect(() => {
    if (!rows.length || typeof onDraftChange !== 'function') {
      return
    }
    for (const row of rows) {
      if (drafts[row.team_id] != null) {
        continue
      }
      if (row.divisions?.length === 1) {
        onDraftChange(row.team_id, String(row.divisions[0].id))
      }
    }
  }, [rows, drafts, onDraftChange])

  if (!rows.length) {
    return (
      <p className="text-sm text-ink-muted">
        Every club already has a division, and this offseason&apos;s moves have destinations.
      </p>
    )
  }

  const incomplete = rows.filter((row) => {
    const value = Number(drafts[row.team_id])
    return !(Number.isFinite(value) && value > 0)
  })

  return (
    <div className="space-y-3">
      <p className="text-sm text-ink-muted">
        Assign destination divisions for promoted or relegated clubs (and any leftover orphans)
        before confirming. Picks apply with the move so schedules are not a year late.
      </p>
      <ul className="space-y-2">
        {rows.map((row) => (
          <li
            key={row.team_id}
            className="flex flex-col gap-2 border border-rule bg-paper-deep px-3 py-2 sm:flex-row sm:items-end"
          >
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-ink">{row.team}</p>
              <p className="text-xs text-ink-muted">
                {row.pending_move
                  ? `${row.movement === 'relegated' ? 'Relegating' : 'Promoting'} to ${
                      row.league || `League #${row.league_id}`
                    }`
                  : row.league || `League #${row.league_id}`}
              </p>
            </div>
            <Field label="Division" className="sm:w-56">
              <SelectInput
                value={drafts[row.team_id] || ''}
                onChange={(event) => onDraftChange?.(row.team_id, event.target.value)}
              >
                <option value="">Select…</option>
                {(row.divisions || []).map((division) => (
                  <option key={division.id} value={division.id}>
                    {division.name}
                  </option>
                ))}
              </SelectInput>
            </Field>
          </li>
        ))}
      </ul>
      {incomplete.length ? (
        <p className="text-xs text-ink-muted">
          Select a division for {incomplete.length} club{incomplete.length === 1 ? '' : 's'} before
          confirming offseason.
        </p>
      ) : null}
    </div>
  )
}
