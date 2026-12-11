import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  filterHubCards,
  homeBracketRoundFilter,
  homeBracketSeriesCount,
  isHomeBracketStage,
  isHomePoolStage,
  pickActiveStage,
  pickFinalStage,
  resolveHomeHub,
  seasonTournaments,
} from './homeHub.js'

describe('seasonTournaments', () => {
  it('returns every tournament when season is null', () => {
    const rows = [
      { id: 1, season: 2024, name: 'A' },
      { id: 2, season: 2025, name: 'B' },
    ]
    assert.equal(seasonTournaments(rows, null).length, 2)
  })

  it('scopes to the live season and keeps all statuses', () => {
    const rows = [
      { id: 1, season: 2025, status: 'pending', name: 'Olympics' },
      { id: 2, season: 2025, status: 'in_progress', name: 'WBC' },
      { id: 3, season: 2025, status: 'complete', name: 'Cup' },
      { id: 4, season: 2024, status: 'complete', name: 'Old' },
    ]
    const scoped = seasonTournaments(rows, 2025)
    assert.deepEqual(
      scoped.map((row) => row.name).sort(),
      ['Cup', 'Olympics', 'WBC'],
    )
  })
})

describe('filterHubCards', () => {
  it('filters by name, status, and meta', () => {
    const cards = [
      { id: 1, kind: 'tournament', name: 'Olympics', status: 'in_progress', meta: '256 teams' },
      { id: 2, kind: 'tournament', name: 'World Cup', status: 'pending', meta: '32 teams' },
      { id: 3, kind: 'league', name: 'NL', status: 'season', meta: 'Leader' },
    ]
    assert.equal(filterHubCards(cards, 'olymp').length, 1)
    assert.equal(filterHubCards(cards, 'pending').length, 1)
    assert.equal(filterHubCards(cards, 'league').length, 1)
    assert.equal(filterHubCards(cards, '').length, 3)
  })
})

describe('resolveHomeHub catalog', () => {
  it('exposes the full season catalog on tournament phases', () => {
    const hub = resolveHomeHub({
      phase: 'intl_phase_i',
      season: 2025,
      tournaments: [
        { id: 1, season: 2025, status: 'pending', phase: 'intl_phase_i', name: 'Olympics' },
        { id: 2, season: 2025, status: 'complete', phase: 'intl_phase_i', name: 'Qualifier' },
      ],
    })
    assert.equal(hub.showTournaments, true)
    assert.equal(hub.liveCups.length, 0)
    assert.equal(hub.catalogCups.length, 2)
  })

  it('restores tournament desk from last choice using the full catalog', () => {
    const hub = resolveHomeHub({
      phase: 'offseason',
      season: 2025,
      tournaments: [{ id: 9, season: 2025, status: 'complete', phase: 'gac', name: 'GAC' }],
      lastChoice: { kind: 'tournament', id: 9 },
    })
    assert.equal(hub.showTournaments, true)
    assert.equal(hub.catalogCups[0].id, 9)
  })
})

describe('pickFinalStage', () => {
  it('returns the highest stage_number', () => {
    const stage = pickFinalStage({
      stages: [
        { id: 1, stage_number: 1, name: 'Groups' },
        { id: 3, stage_number: 3, name: 'Final' },
        { id: 2, stage_number: 2, name: 'Semis' },
      ],
    })
    assert.equal(stage?.name, 'Final')
    assert.equal(stage?.stage_number, 3)
  })

  it('returns null without stages', () => {
    assert.equal(pickFinalStage(null), null)
    assert.equal(pickFinalStage({}), null)
    assert.equal(pickFinalStage({ stages: [] }), null)
  })
})

describe('pickActiveStage', () => {
  it('returns the in-progress stage before later pending finals', () => {
    const stage = pickActiveStage({
      stages: [
        { id: 1, stage_number: 1, name: 'Race', status: 'in_progress' },
        { id: 2, stage_number: 2, name: 'Bracket', status: 'pending' },
        { id: 4, stage_number: 4, name: 'Final', status: 'pending' },
      ],
    })
    assert.equal(stage?.name, 'Race')
  })

  it('treats missing status as incomplete (slim Olympics payloads)', () => {
    const stage = pickActiveStage({
      stages: [
        { id: 1, stage_number: 1, name: 'Olympic Tournament', status: null },
        { id: 2, stage_number: 2, name: 'Unused Final', status: 'pending' },
      ],
    })
    assert.equal(stage?.name, 'Olympic Tournament')
  })

  it('falls back to the final stage when every stage is complete', () => {
    const stage = pickActiveStage({
      stages: [
        { id: 1, stage_number: 1, name: 'Race', status: 'complete' },
        { id: 2, stage_number: 2, name: 'Final', status: 'complete' },
      ],
    })
    assert.equal(stage?.name, 'Final')
  })
})

describe('home stage presentation', () => {
  it('does not treat Olympics field preview groups as pool standings', () => {
    const stage = {
      format: 'single_elim',
      groups: [{ id: 1, name: 'Field', preview: true, entries: [{ id: null }] }],
      bracket_games: [],
    }
    assert.equal(isHomePoolStage(stage), false)
    assert.equal(isHomeBracketStage(stage), false)
  })

  it('recognizes pool formats with groups', () => {
    assert.equal(isHomePoolStage({ format: 'pool_play', groups: [{ id: 1 }] }), true)
    assert.equal(isHomeBracketStage({ format: 'pool_play', groups: [{ id: 1 }], bracket_games: [{ id: 1 }] }), false)
  })

  it('focuses large brackets on the current round', () => {
    const stage = {
      current_bracket_round: 2,
      bracket_game_count: 255,
      bracket_games: Array.from({ length: 64 }, (_, index) => ({ bracket_slot: `W-R1-M${index + 1}` })),
    }
    assert.equal(homeBracketSeriesCount(stage), 64)
    assert.equal(homeBracketRoundFilter(stage), 'W|2')
    assert.equal(homeBracketRoundFilter({ bracket_game_count: 8, current_bracket_round: 1 }), 'all')
  })
})
