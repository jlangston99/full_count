/*
 * FILE GUIDE — SimMenu.jsx
 * What this is: Header simulation controls — next event and bulk sim.
 * What the user sees: Next Event, Bulk Sim, and Undo last sim.
 * API endpoints: POST /api/sim/next-event, /api/sim/next-day, /api/sim/to-season-milestone,
 *   GET/POST /api/sim/undo
 */
// --- Section: Imports ---
import { useEffect, useMemo, useState } from 'react'

import {
  buildFutureCalendarSimOptions,
  canUndoLastSim,
  nextEventOption,
  nextEventShortcutHint,
} from '../lib/simControls.js'
import { BULK_SIM_OPTION_KEY, readStorageKey, writeStorageKey } from '../lib/storageKeys.js'

const TOURNAMENT_PHASES = new Set([
  'intl_phase_i',
  'intl_phase_ii',
  'intl_phase_iii',
  'preseason_phase_i',
  'preseason_phase_ii',
  'preseason_phase_iii',
  'postseason_i',
  'postseason_ii',
  'gac',
  'playoffs',
])

const LEAGUE_PHASES = new Set(['league'])

const simDayOption = { id: 'sim-day', label: 'Sim day', path: '/api/sim/next-day' }

const tournamentBulkOptions = [
  simDayOption,
  {
    id: 'next-round',
    label: 'Sim to next round',
    path: '/api/sim/to-season-milestone',
    body: { milestone: 'next_round' },
  },
  {
    id: 'end-stage',
    label: 'Sim to end of stage',
    path: '/api/sim/to-season-milestone',
    body: { milestone: 'end_stage' },
  },
  {
    id: 'end-tournament',
    label: 'Sim to end of tournament',
    path: '/api/sim/to-season-milestone',
    body: { milestone: 'end_tournament' },
  },
  {
    id: 'end-phase',
    label: 'Sim to end of event',
    path: '/api/sim/to-season-milestone',
    body: { milestone: 'end_phase' },
  },
]

const leagueBulkOptions = [
  simDayOption,
  {
    id: 'midseason',
    label: 'Sim to midseason',
    path: '/api/sim/to-season-milestone',
    body: { milestone: 'midseason' },
  },
  {
    id: 'end-season',
    label: 'Sim to end of season',
    path: '/api/sim/to-season-milestone',
    body: { milestone: 'end_season' },
  },
]

const fallbackBulkOptions = [simDayOption]

/**
 * Return bulk sim menu options appropriate for the current season phase.
 */
function bulkOptionsForPhase(phase, scheduleKind, calendarRows = []) {
  let phaseOptions
  if (scheduleKind === 'league' || (!scheduleKind && phase && LEAGUE_PHASES.has(phase))) {
    phaseOptions = leagueBulkOptions
  } else if (
    (scheduleKind && scheduleKind !== 'offseason' && scheduleKind !== 'league')
    || (phase && TOURNAMENT_PHASES.has(phase))
  ) {
    phaseOptions = tournamentBulkOptions
  } else {
    phaseOptions = fallbackBulkOptions
  }
  const futureOptions = buildFutureCalendarSimOptions({ calendarRows })
  return [...phaseOptions, ...futureOptions]
}

const controlClassName =
  'inline-flex h-9 items-center border border-rule bg-paper-raised px-3 text-xs font-semibold tracking-[0.08em] text-ink transition hover:border-rule-strong hover:bg-paper-deep disabled:cursor-wait disabled:opacity-60'

const primaryButtonClassName =
  'inline-flex h-9 items-center border border-accent bg-accent px-3 text-xs font-semibold uppercase tracking-[0.12em] text-white transition hover:brightness-110 disabled:cursor-wait disabled:opacity-60'

const bulkButtonClassName =
  'inline-flex h-9 items-center border border-link bg-paper-raised px-3 text-xs font-semibold uppercase tracking-[0.12em] text-link transition hover:bg-paper-deep disabled:cursor-wait disabled:opacity-60'

const selectClassName =
  'h-9 min-w-0 max-w-[11rem] border border-rule bg-paper-raised px-2 text-xs font-semibold normal-case tracking-normal text-ink outline-none transition focus:border-link disabled:cursor-wait disabled:opacity-60'

const undoButtonClassName =
  `${controlClassName} uppercase tracking-[0.12em] text-ink-muted disabled:cursor-not-allowed disabled:opacity-40`

/**
 * Load the user last bulk-sim choice from localStorage, or a sensible default.
 */
function readStoredBulkOptionId(phase, scheduleKind, calendarRows = []) {
  const options = bulkOptionsForPhase(phase, scheduleKind, calendarRows)
  const stored = readStorageKey(BULK_SIM_OPTION_KEY)
  if (stored && options.some((option) => option.id === stored)) {
    return stored
  }
  return options[options.length - 1]?.id ?? 'sim-day'
}

/**
 * Render Next Event and Bulk Sim buttons with phase-aware options.
 */
function SimMenu({
  loading,
  onSim,
  onUndo,
  undoAvailable = false,
  undoBusy = false,
  currentPhase,
  scheduleKind = null,
  currentEventName = null,
  currentEventAbbr = null,
  calendarRows = [],
}) {
  const bulkSimOptions = useMemo(
    () => bulkOptionsForPhase(currentPhase, scheduleKind, calendarRows),
    [currentPhase, scheduleKind, calendarRows],
  )
  const [userBulkOptionId, setUserBulkOptionId] = useState(() =>
    readStoredBulkOptionId(currentPhase, scheduleKind, calendarRows),
  )
  // Derive a valid option for the current phase without syncing state in an effect.
  const bulkOptionId = bulkSimOptions.some((option) => option.id === userBulkOptionId)
    ? userBulkOptionId
    : bulkSimOptions[bulkSimOptions.length - 1]?.id ?? 'sim-day'

  useEffect(() => {
    writeStorageKey(BULK_SIM_OPTION_KEY, bulkOptionId)
  }, [bulkOptionId])

  const bulkOption = bulkSimOptions.find((option) => option.id === bulkOptionId) ?? bulkSimOptions[0]
  const undoEnabled = canUndoLastSim({ available: undoAvailable, simBusy: loading, undoBusy })
  const nextToken =
    currentEventAbbr ||
    (scheduleKind === 'league' || currentPhase === 'league' ? 'LEAGUE' : null) ||
    currentEventName ||
    'EVENT'
  const nextLabel = `Sim to next event: ${currentEventName || nextToken}`
  const nextText = `NEXT: ${String(nextToken).toUpperCase()}`

  const busyTitle = loading ? 'Simulation in progress — wait for it to finish' : null

  return (
    <div className="flex flex-nowrap items-center gap-2">
      <button
        type="button"
        onClick={() => onSim(nextEventOption)}
        disabled={loading}
        aria-label={loading ? 'Simulation in progress' : nextLabel}
        aria-description={nextEventShortcutHint}
        title={busyTitle || `${nextLabel}. ${nextEventShortcutHint}`}
        className={primaryButtonClassName}
      >
        {loading ? 'IN PROGRESS…' : nextText}
      </button>
      <button
        type="button"
        onClick={() => onSim(bulkOption)}
        disabled={loading}
        aria-label={loading ? 'Simulation in progress' : `Run ${bulkOption.label}`}
        title={busyTitle || undefined}
        className={bulkButtonClassName}
      >
        {loading ? 'LOCKED' : 'BULK'}
      </button>
      <select
        value={bulkOptionId}
        onChange={(event) => setUserBulkOptionId(event.target.value)}
        disabled={loading}
        aria-label="Sim length"
        title={busyTitle || undefined}
        className={selectClassName}
      >
        {bulkSimOptions.map((option) => (
          <option key={option.id} value={option.id}>
            {option.label}
          </option>
        ))}
      </select>
      <button
        type="button"
        onClick={onUndo}
        disabled={!undoEnabled}
        aria-label="Undo last sim"
        title={
          loading
            ? busyTitle
            : undoEnabled
              ? 'Restore the world to before the last sim'
              : 'No sim step to undo'
        }
        className={undoButtonClassName}
      >
        {undoBusy ? '…' : 'Undo'}
      </button>
    </div>
  )
}

export default SimMenu
