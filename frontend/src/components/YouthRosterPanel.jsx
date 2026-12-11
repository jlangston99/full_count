/*
 * FILE GUIDE — YouthRosterPanel.jsx
 * What this is: Commissioner preview and edit for a U18 or U21 national roster.
 * What the user sees: Each nation's auto-picked amateurs, with add/remove before sim.
 * API endpoints: GET/PUT /api/tournaments/:id/youth-rosters, POST .../reset
 */
import { useState } from 'react'

import { EmptyState, ErrorState, LoadingState, Panel } from './AppSection.jsx'
import { ActionButton, SelectInput } from './AuthoringKit.jsx'
import { postJson, putJson, useJson } from '../lib/api.js'

function playerLabel(player) {
  return `${player.name} · ${player.position} · age ${player.age} · ${player.overall}`
}

/**
 * One nation's roster card.
 */
function NationRoster({ tournamentId, roster, onChange }) {
  const [playerId, setPlayerId] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const selectedIds = new Set((roster.players || []).map((player) => player.id))
  const available = (roster.eligible || []).filter((player) => !selectedIds.has(player.id))

  async function save(nextIds) {
    setBusy(true)
    setError(null)
    try {
      await putJson(`/api/tournaments/${tournamentId}/youth-rosters/${roster.team_id}`, {
        player_ids: nextIds,
      })
      onChange()
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  async function resetAuto() {
    setBusy(true)
    setError(null)
    try {
      await postJson(`/api/tournaments/${tournamentId}/youth-rosters/${roster.team_id}/reset`, {})
      onChange()
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="border border-rule bg-paper-deep p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink">{roster.nation_name}</h3>
        <span className="text-xs uppercase tracking-[0.16em] text-ink-faint">
          {roster.commissioner_edited ? 'Commissioner edit' : 'Automatic'}
          {' · '}
          {roster.players?.length || 0} players
        </span>
      </div>
      {error ? <p className="mt-2 text-sm text-danger">{error.message || 'Could not save this roster.'}</p> : null}
      <ul className="mt-3 space-y-1 text-sm text-ink">
        {(roster.players || []).map((player) => (
          <li key={player.id} className="flex items-center justify-between gap-3">
            <span>{playerLabel(player)}</span>
            <button
              type="button"
              disabled={busy}
              className="text-xs font-semibold uppercase tracking-[0.14em] text-danger disabled:opacity-50"
              onClick={() => save((roster.players || []).filter((row) => row.id !== player.id).map((row) => row.id))}
            >
              Remove
            </button>
          </li>
        ))}
      </ul>
      {!roster.players?.length ? <p className="mt-3 text-sm text-ink-muted">No amateurs selected yet.</p> : null}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <SelectInput value={playerId} onChange={(event) => setPlayerId(event.target.value)} disabled={busy}>
          <option value="">Add an eligible amateur</option>
          {available.map((player) => (
            <option key={player.id} value={String(player.id)}>
              {playerLabel(player)}
            </option>
          ))}
        </SelectInput>
        <ActionButton
          type="button"
          disabled={busy || !playerId}
          onClick={() => {
            const next = [...(roster.players || []).map((player) => player.id), Number(playerId)]
            setPlayerId('')
            save(next)
          }}
        >
          Add
        </ActionButton>
        <ActionButton type="button" disabled={busy || !roster.commissioner_edited} onClick={resetAuto}>
          Reset to auto
        </ActionButton>
      </div>
    </div>
  )
}

/**
 * Roster preview for a youth tournament. Hidden by the parent when there is no age band.
 */
export default function YouthRosterPanel({ tournamentId }) {
  const preview = useJson(`/api/tournaments/${tournamentId}/youth-rosters`, { deps: [tournamentId] })

  if (preview.loading && !preview.data) {
    return <LoadingState label="Loading age-group rosters..." />
  }
  if (preview.error) {
    return <ErrorState error={preview.error} onRetry={preview.reload} />
  }
  if (!preview.data) {
    return null
  }

  const data = preview.data
  return (
    <Panel
      title={`${String(data.age_band || '').toUpperCase()} rosters`}
      subtitle={`Top amateurs through age ${data.age_year} on ${data.cutoff_date}. Cap ${data.roster_cap}.`}
    >
      <p className="text-sm leading-6 text-ink-muted">{data.age_as_of_rule}</p>
      <p className="mt-2 text-sm leading-6 text-ink-muted">{data.nation_eligibility_rule}</p>
      {data.rosters?.length ? (
        <div className="mt-4 space-y-4">
          {data.rosters.map((roster) => (
            <NationRoster
              key={roster.team_id}
              tournamentId={tournamentId}
              roster={roster}
              onChange={preview.reload}
            />
          ))}
        </div>
      ) : (
        <EmptyState
          title="No nations in the field yet"
          description="Choose national entrants on the edit screen. Rosters fill from the top eligible amateurs when you come back."
        />
      )}
    </Panel>
  )
}
