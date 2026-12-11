/*
 * FILE GUIDE — standingsSpotMarker.test.js
 * What this is: Unit tests for SIM-369 X/WC club-name spot markers.
 * What the user sees: N/A — CLI tests for resolveSpotMarker / formatClubNameWithSpot.
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  formatClubNameWithSpot,
  resolveAllSpotMarkers,
  resolveMovementMarkers,
  resolveSpotMarker,
} from './standings.js'

describe('resolveSpotMarker', () => {
  it('prefers API spot_marker when set', () => {
    assert.equal(resolveSpotMarker({ spot_marker: 'X', advancement_markers: ['wc'] }), 'X')
    assert.equal(resolveSpotMarker({ spot_marker: 'WC' }), 'WC')
  })

  it('maps primary advancement markers to X', () => {
    for (const marker of ['z', 'y', 'x', 'v']) {
      assert.equal(resolveSpotMarker({ advancement_markers: [marker] }), 'X')
    }
  })

  it('maps wc advancement marker to WC', () => {
    assert.equal(resolveSpotMarker({ advancement_markers: ['wc'] }), 'WC')
  })

  it('prefers X over WC when both advancement markers apply', () => {
    assert.equal(resolveSpotMarker({ advancement_markers: ['x', 'wc'] }), 'X')
  })

  it('falls back to wildcard_group then relegation qualifications', () => {
    assert.equal(resolveSpotMarker({ wildcard_group: 'direct_playoff' }), 'X')
    assert.equal(resolveSpotMarker({ wildcard_group: 'wildcard' }), 'WC')
    assert.equal(
      resolveSpotMarker({ qualifications: [{ rule_type: 'playoff', direct_playoff: true }] }),
      'X',
    )
    assert.equal(
      resolveSpotMarker({ qualifications: [{ rule_type: 'wildcard', wildcard_slot: true }] }),
      'WC',
    )
  })

  it('prefers playoff over wildcard qualifications', () => {
    assert.equal(
      resolveSpotMarker({
        qualifications: [
          { rule_type: 'playoff', direct_playoff: true },
          { rule_type: 'wildcard', wildcard_slot: true },
        ],
      }),
      'X',
    )
  })

  it('returns null outside the field', () => {
    assert.equal(resolveSpotMarker({}), null)
    assert.equal(resolveSpotMarker({ qualifications: [{ rule_type: 'top_n' }] }), null)
  })
})

describe('formatClubNameWithSpot', () => {
  it('combines X/WC with P/R movement suffixes', () => {
    assert.equal(
      formatClubNameWithSpot({
        name: 'Berlin',
        spot_marker: 'X',
        qualifications: [{ rule_type: 'top_n', category: 'promotion' }],
      }),
      'Berlin— X— P',
    )
    assert.equal(
      formatClubNameWithSpot({
        name: 'Rome',
        spot_marker: 'WC',
        movement: 'relegated',
      }),
      'Rome— WC— R',
    )
  })

  it('uses active promotion/relegation qualifications and frozen movement', () => {
    assert.deepEqual(resolveMovementMarkers({
      qualifications: [
        { rule_type: 'top_n', category: 'promotion' },
        { rule_type: 'bottom_n', category: 'relegation' },
      ],
    }), ['P', 'R'])
    assert.deepEqual(resolveAllSpotMarkers({
      spot_marker: 'X',
      movement: 'promoted',
    }), ['X', 'P'])
  })

  it('appends em-dash X/WC suffix', () => {
    assert.equal(formatClubNameWithSpot({ name: 'Berlin', spot_marker: 'X' }), 'Berlin— X')
    assert.equal(formatClubNameWithSpot({ name: 'Paris', spot_marker: 'WC' }), 'Paris— WC')
    assert.equal(formatClubNameWithSpot({ name: 'Berlin— X' }).includes('\u2014'), true)
  })

  it('leaves unmarked clubs unchanged', () => {
    assert.equal(formatClubNameWithSpot({ name: 'Rome' }), 'Rome')
  })
})
