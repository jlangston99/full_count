/*
 * FILE GUIDE — calendarEventFilter.test.js
 * What this is: Case-insensitive calendar event search and reorder-after-filter checks.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { orderAfterCalendarSlot } from './calendarPosition.js'
import {
  calendarEventsEmptyText,
  emptyCalendarEventFilters,
  filterCalendarEvents,
  hasActiveCalendarEventFilters,
} from './calendarEventFilter.js'

const rows = [
  { id: 1, name: 'Offseason', detail: 'Free agency window', kind: 'offseason', status: 'complete' },
  { id: 2, name: 'World Cup', detail: 'National team phase', kind: 'tournament', status: 'in_progress' },
  { id: 3, name: 'League', detail: 'Regular season', kind: 'league', status: 'pending' },
  { id: 4, name: 'Playoffs', detail: null, kind: 'playoffs', status: 'pending' },
  { id: 5, name: 'GAC', detail: 'Club championship', kind: 'gac', status: 'pending', abbreviation: 'GAC' },
]

describe('filterCalendarEvents', () => {
  it('filters case-insensitively across name, detail, and metadata without reordering', () => {
    const byName = filterCalendarEvents(rows, { query: 'world cup' })
    assert.deepEqual(
      byName.map((row) => row.id),
      [2],
    )

    const byDetail = filterCalendarEvents(rows, { query: 'FREE AGENCY' })
    assert.deepEqual(
      byDetail.map((row) => row.id),
      [1],
    )

    const byKind = filterCalendarEvents(rows, { query: 'Playoffs' })
    assert.deepEqual(
      byKind.map((row) => row.id),
      [4],
    )

    const byStatus = filterCalendarEvents(rows, { status: 'pending' })
    assert.deepEqual(
      byStatus.map((row) => row.id),
      [3, 4, 5],
    )

    const byType = filterCalendarEvents(rows, { kind: 'tournament', query: 'CUP' })
    assert.deepEqual(
      byType.map((row) => row.id),
      [2],
    )
  })

  it('returns an empty list when nothing matches an active filter', () => {
    const filtered = filterCalendarEvents(rows, { query: 'does-not-exist' })
    assert.deepEqual(filtered, [])
    assert.equal(
      calendarEventsEmptyText(rows, { query: 'does-not-exist' }),
      'No events match this search. Clear filters to see the full season order.',
    )
    assert.equal(calendarEventsEmptyText([], emptyCalendarEventFilters()), 'No events found for this season.')
    assert.equal(hasActiveCalendarEventFilters({ query: 'x' }), true)
    assert.equal(hasActiveCalendarEventFilters(emptyCalendarEventFilters()), false)
  })

  it('keeps full-season reorder semantics after filtering the view', () => {
    const visible = filterCalendarEvents(rows, { status: 'pending' })
    assert.deepEqual(
      visible.map((row) => row.id),
      [3, 4, 5],
    )

    // Position dropdowns and PATCH order still use the underlying season list.
    const nextOrder = orderAfterCalendarSlot(rows, 5, 'start')
    assert.deepEqual(nextOrder, [5, 1, 2, 3, 4])

    const filteredOrder = orderAfterCalendarSlot(visible, 5, 'start')
    assert.notDeepEqual(filteredOrder, nextOrder)
  })
})
