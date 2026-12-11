/*
 * FILE GUIDE — calendarPosition.test.js
 * What this is: Slot labels for the year-list dropdown.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  calendarPositionOptions,
  calendarSlotValue,
  currentCalendarPositionValue,
  defaultCalendarPositionValue,
  ordinal,
  orderAfterCalendarSlot,
  resolveCalendarPositionValue,
} from './calendarPosition.js'

const rows = [
  { id: 1, name: 'Offseason', kind: 'offseason' },
  { id: 2, name: 'World Cup', kind: 'tournament', tournament_id: 10 },
  { id: 3, name: 'League', kind: 'league' },
  { id: 4, name: 'Playoffs', kind: 'playoffs' },
  { id: 5, name: 'GAC', kind: 'gac' },
]

describe('ordinal', () => {
  it('uses st/nd/rd/th including teens', () => {
    assert.equal(ordinal(1), '1st')
    assert.equal(ordinal(2), '2nd')
    assert.equal(ordinal(3), '3rd')
    assert.equal(ordinal(4), '4th')
    assert.equal(ordinal(11), '11th')
    assert.equal(ordinal(21), '21st')
  })
})

describe('calendarPositionOptions', () => {
  it('names every insert slot from neighbors', () => {
    const options = calendarPositionOptions(rows)
    assert.deepEqual(
      options.map((row) => row.label),
      [
        '1st, before Offseason',
        '2nd, after Offseason before World Cup',
        '3rd, after World Cup before League',
        '4th, after League before Playoffs',
        '5th, after Playoffs before GAC',
        '6th, after GAC',
      ],
    )
    assert.equal(options[0].value, 'start')
    assert.equal(options[2].value, 'after:2')
  })

  it('omits the event being moved from neighbor names', () => {
    const options = calendarPositionOptions(rows, { excludeId: 2 })
    assert.deepEqual(
      options.map((row) => row.label),
      [
        '1st, before Offseason',
        '2nd, after Offseason before League',
        '3rd, after League before Playoffs',
        '4th, after Playoffs before GAC',
        '5th, after GAC',
      ],
    )
  })
})

describe('defaults and current slot', () => {
  it('defaults to the slot before League', () => {
    assert.equal(defaultCalendarPositionValue(rows), 'after:2')
  })

  it('reads the occupied slot for an existing cup', () => {
    assert.equal(calendarSlotValue(rows, 2), 'after:1')
    assert.equal(currentCalendarPositionValue(rows, { id: 10, type: 'international' }), 'after:1')
    assert.equal(currentCalendarPositionValue(rows, { type: 'gac' }), 'after:4')
  })

  it('maps before_league to the slot before League', () => {
    assert.equal(resolveCalendarPositionValue('before_league', rows), 'after:2')
    assert.equal(resolveCalendarPositionValue('', rows, { id: 10, type: 'international' }), 'after:1')
  })
})

describe('orderAfterCalendarSlot', () => {
  it('moves a row to the chosen slot', () => {
    assert.deepEqual(orderAfterCalendarSlot(rows, 5, 'start'), [5, 1, 2, 3, 4])
    assert.deepEqual(orderAfterCalendarSlot(rows, 2, 'after:4'), [1, 3, 4, 2, 5])
  })
})
