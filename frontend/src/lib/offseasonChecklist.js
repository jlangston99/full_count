/*
 * FILE GUIDE — offseasonChecklist.js
 * What this is: Commissioner sign-off items before leaving offseason.
 * What the user sees: Checkboxes on Calendar during a pending offseason.
 */

export const OFFSEASON_CHECKLIST_ITEMS = [
  { id: 'add-leagues', label: 'Add New Leagues', to: '/create-league' },
  { id: 'add-teams', label: 'Add New Teams', to: '/franchise-map?mode=expansion' },
  { id: 'edit-leagues', label: 'Edit Current Leagues', to: '/leagues' },
  { id: 'edit-teams', label: 'Edit Current Teams', to: '/teams' },
  { id: 'add-tournaments', label: 'Add New Tournaments', to: '/create-tournament' },
  { id: 'edit-tournaments', label: 'Edit Current Tournaments', to: '/tournaments' },
  {
    id: 'assign-divisions',
    label: 'Assign divisions for promo/rel clubs (with the move)',
    to: null,
    anchor: 'offseason-assign-divisions',
  },
  {
    id: 'confirm-structure',
    label: 'Confirm Schedules, Berths, and Tournament structure',
    to: null,
  },
]

function storageKey(season) {
  return `ootp-offseason-checklist:${season}`
}

export function readOffseasonChecklist(season) {
  if (season == null) {
    return []
  }
  try {
    const raw = localStorage.getItem(storageKey(season))
    const parsed = raw ? JSON.parse(raw) : []
    if (!Array.isArray(parsed)) {
      return []
    }
    const allowed = new Set(OFFSEASON_CHECKLIST_ITEMS.map((item) => item.id))
    return parsed.filter((id) => allowed.has(id))
  } catch {
    return []
  }
}

export function writeOffseasonChecklist(season, ids) {
  if (season == null) {
    return
  }
  try {
    localStorage.setItem(storageKey(season), JSON.stringify(ids))
  } catch {
    // ignore storage errors
  }
}

export function offseasonChecklistComplete(checkedIds) {
  const checked = new Set(checkedIds || [])
  return OFFSEASON_CHECKLIST_ITEMS.every((item) => checked.has(item.id))
}
