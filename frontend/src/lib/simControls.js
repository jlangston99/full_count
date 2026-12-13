/**
 * Shared simulation controls — next-event option and keyboard shortcut helpers.
 */

export const NEXT_EVENT_SHORTCUT_KEY = 'n'

export const nextEventOption = {
  id: 'next-event',
  label: 'Sim to next event',
  path: '/api/sim/next-event',
}

export const nextEventShortcutHint = 'Press N for next event'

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

export const tournamentBulkOptions = [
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
export function bulkOptionsForPhase(phase, scheduleKind, calendarRows = []) {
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

export function buildFutureCalendarSimOptions({
  calendarRows = [],
} = {}) {
  const rows = [...(calendarRows || [])]
  const currentIndex = rows.find((row) => row?.current)
    ? Number(rows.find((row) => row.current).schedule_index)
    : null
  const options = rows
    .filter((row) => String(row?.kind || '').toLowerCase() !== 'offseason')
    .filter((row) => row?.current !== true)
    .filter((row) => row?.status !== 'complete')
    .filter((row) => currentIndex === null || Number(row.schedule_index) > currentIndex)
    .sort((left, right) => Number(left.schedule_index ?? 0) - Number(right.schedule_index ?? 0))
    .map((row) => ({
      id: `schedule-${row.id}`,
      label: `Sim through ${row.name || 'event'}`,
      path: '/api/sim/to-season-milestone',
      body: { milestone: `schedule:${row.id}` },
    }))

  options.push({
    id: 'end-year',
    label: 'Sim to end of the year',
    path: '/api/sim/to-season-milestone',
    body: { milestone: 'end_year' },
  })
  return options
}

/**
 * Undo last sim is available only when a checkpoint exists and sim is idle.
 * A second undo stays disabled until another sim captures a new checkpoint.
 */
export function canUndoLastSim({ available = false, simBusy = false, undoBusy = false } = {}) {
  return Boolean(available) && !simBusy && !undoBusy
}

/**
 * True when the active element is a text entry control.
 */
export function isTextInputFocused(activeElement = typeof document !== 'undefined' ? document.activeElement : null) {
  if (!activeElement) {
    return false
  }
  const tag = activeElement.tagName?.toLowerCase()
  if (tag === 'input' || tag === 'textarea' || tag === 'select') {
    return true
  }
  return Boolean(activeElement.isContentEditable)
}

/**
 * True when an app dialog is open in the document.
 */
export function isModalOpen(root = typeof document !== 'undefined' ? document : null) {
  if (!root?.querySelector) {
    return false
  }
  return Boolean(root.querySelector('[role="dialog"]'))
}

/**
 * Decide whether the next-event shortcut should fire.
 */
export function shouldTriggerNextEventShortcut({
  simBusy = false,
  modalOpen = false,
  textInputFocused = false,
} = {}) {
  if (simBusy || modalOpen || textInputFocused) {
    return false
  }
  return true
}

/**
 * True when the key event matches the next-event shortcut (plain N).
 */
export function isNextEventShortcutKey(event) {
  if (event.defaultPrevented) {
    return false
  }
  if (event.metaKey || event.ctrlKey || event.altKey) {
    return false
  }
  return event.key === 'n' || event.key === 'N'
}

/**
 * Build a document keydown handler for the next-event shortcut.
 */
export function createNextEventKeydownHandler({
  onTrigger,
  getSimBusy = () => false,
  getModalOpen = isModalOpen,
  getTextInputFocused = isTextInputFocused,
} = {}) {
  if (typeof onTrigger !== 'function') {
    throw new TypeError('createNextEventKeydownHandler requires onTrigger')
  }

  return (event) => {
    if (!isNextEventShortcutKey(event)) {
      return
    }
    if (
      !shouldTriggerNextEventShortcut({
        simBusy: getSimBusy(),
        modalOpen: getModalOpen(),
        textInputFocused: getTextInputFocused(),
      })
    ) {
      return
    }
    event.preventDefault()
    onTrigger()
  }
}
