import assert from 'node:assert/strict'
import test from 'node:test'

import { berthSourceKind } from './berthSource.js'

test('berth source prefers a tournament only when its logo resolved', () => {
  assert.equal(
    berthSourceKind({
      source_tournament: { id: 1, name: 'World Baseball Classic', logo_missing: false },
      source_league: { id: 2, name: 'League' },
    }),
    'tournament',
  )
})

test('berth source falls back to inferred league when tournament logo is missing', () => {
  assert.equal(
    berthSourceKind({
      source_tournament: { id: 1, name: 'PBL Playoffs', logo_missing: true },
      source_league: { id: 2, name: 'Pacific Baseball League' },
    }),
    'league',
  )
})

test('berth source keeps the previously working direct league row', () => {
  assert.equal(
    berthSourceKind({
      source_tournament: null,
      source_league: { id: 2, name: 'Pacific Baseball League' },
    }),
    'league',
  )
})

test('unresolved and open berths stay plain text', () => {
  assert.equal(berthSourceKind({ source_tournament_id: 9, source_tournament_name: 'Old Cup' }), 'tournament_link')
  assert.equal(berthSourceKind({}), 'text')
})
