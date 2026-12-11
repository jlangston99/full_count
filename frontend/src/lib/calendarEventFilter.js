/*
 * FILE GUIDE — calendarEventFilter.js
 * What this is: Client-side search/filter for season calendar event rows.
 * What the user sees: Search box + status/type filters above the Calendar table.
 * API endpoints: None. Filters the loaded /api/calendar/:season payload in place order.
 */

export const CALENDAR_EVENT_STATUSES = [
  { value: 'pending', label: 'Pending' },
  { value: 'in_progress', label: 'In progress' },
  { value: 'complete', label: 'Complete' },
]

export const CALENDAR_EVENT_KINDS = [
  { value: 'offseason', label: 'Offseason' },
  { value: 'tournament', label: 'Tournament' },
  { value: 'family', label: 'Family' },
  { value: 'league', label: 'League' },
  { value: 'playoffs', label: 'Playoffs' },
  { value: 'gac', label: 'GAC' },
]

/**
 * Empty filter state for the calendar event desk.
 */
export function emptyCalendarEventFilters() {
  return {
    query: '',
    status: '',
    kind: '',
  }
}

/**
 * True when any search/status/type filter is active.
 */
export function hasActiveCalendarEventFilters(filters = emptyCalendarEventFilters()) {
  return Boolean(
    String(filters.query || '').trim() ||
      String(filters.status || '').trim() ||
      String(filters.kind || '').trim(),
  )
}

/**
 * Case-insensitive haystack: name, detail, kind, status, family key, abbreviation.
 * Intentionally omits ISO / Gregorian date fields — Calendar UI uses Day N / season year only.
 */
export function calendarEventSearchText(row = {}) {
  return [
    row.name,
    row.detail,
    row.kind,
    row.status,
    row.family_key,
    row.abbreviation,
  ]
    .filter((value) => value != null && String(value).trim() !== '')
    .join(' ')
    .toLowerCase()
}

/**
 * Filter season calendar rows without reordering. Reorder still uses the full list.
 */
export function filterCalendarEvents(rows = [], filters = emptyCalendarEventFilters()) {
  const query = String(filters.query || '')
    .trim()
    .toLowerCase()
  const status = String(filters.status || '')
    .trim()
    .toLowerCase()
  const kind = String(filters.kind || '')
    .trim()
    .toLowerCase()

  return (rows || []).filter((row) => {
    if (status && String(row.status || '').toLowerCase() !== status) {
      return false
    }
    if (kind && String(row.kind || '').toLowerCase() !== kind) {
      return false
    }
    if (query && !calendarEventSearchText(row).includes(query)) {
      return false
    }
    return true
  })
}

/**
 * Distinct empty copy: no season events vs active filter with zero matches.
 */
export function calendarEventsEmptyText(rows = [], filters = emptyCalendarEventFilters()) {
  if (!(rows || []).length) {
    return 'No events found for this season.'
  }
  if (hasActiveCalendarEventFilters(filters)) {
    return 'No events match this search. Clear filters to see the full season order.'
  }
  return 'No events found for this season.'
}
