import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { formatSeasonHeader } from './format.js'
import {
  activeEventName,
  buildSeasonEvents,
  orderDirectoryRows,
} from './seasonEvents.js'

const calendarRows = [
  'offseason',
  'intl_phase_i',
  'intl_phase_ii',
  'intl_phase_iii',
  'preseason_phase_i',
  'preseason_phase_ii',
  'preseason_phase_iii',
  'league',
  'postseason_i',
  'postseason_ii',
  'gac',
].map((phase, index) => ({
  id: index + 1,
  season: 2009,
  phase,
  status: phase === 'preseason_phase_iii' ? 'in_progress' : phase === 'league' || phase.startsWith('post') || phase === 'gac' ? 'pending' : 'complete',
  start_day: 1,
  end_day: phase === 'league' ? 166 : 1,
}))

function tournament(id, name, phase, extra = {}) {
  const phaseIndex = {
    intl_phase_i: 1,
    preseason_phase_iii: 6,
    postseason_i: 8,
    postseason_ii: 9,
  }[phase]
  return {
    id,
    name,
    season: 2009,
    phase,
    type: extra.type || 'international',
    status: extra.status || 'complete',
    family_key: extra.family_key || null,
    family_tier: extra.family_tier ?? null,
    runtime_order: [2009, phaseIndex, id],
  }
}

const tournaments = [
  ...Array.from({ length: 13 }, (_, index) =>
    tournament(30 + index, `Big XII Tables ${index + 1}`, 'intl_phase_i', {
      type: 'wbl',
      family_key: 'wbl',
      family_tier: index + 1,
      status: 'complete',
    }),
  ),
  tournament(44, 'WorldWide Fight', 'preseason_phase_iii', { type: 'league_cup', status: 'in_progress' }),
  tournament(43, 'AL Playoffs', 'postseason_i', { type: 'postseason_i', status: 'in_progress' }),
  tournament(45, 'Global Assembly of Champions', 'postseason_ii', { type: 'gac', status: 'upcoming' }),
]

describe('buildSeasonEvents', () => {
  const events = buildSeasonEvents({ season: 2009, calendarRows, tournaments })

  it('lists named events in play order and skips empty phase windows', () => {
    assert.deepEqual(
      events.map((row) => row.name),
      ['Offseason', 'Big XII Tables', 'WorldWide Fight', 'League', 'Playoffs', 'GAC'],
    )
    assert.equal(events.some((row) => String(row.name).includes('International Phase')), false)
    assert.equal(events.some((row) => String(row.phase || '').startsWith('intl_phase_ii')), false)
    assert.equal(events.some((row) => row.phase === 'preseason_phase_i'), false)
  })

  it('keeps playoffs and GAC as two blocks and one Big XII row', () => {
    const playoffs = events.filter((row) => row.key === 'playoffs')
    const gac = events.filter((row) => row.key === 'gac')
    const bigXii = events.filter((row) => row.key === 'wbl-2009')
    assert.equal(playoffs.length, 1)
    assert.equal(gac.length, 1)
    assert.equal(bigXii.length, 1)
    assert.equal(bigXii[0].href, '/tournaments/family/bigxii')
    assert.equal(playoffs[0].href, '/tournaments?scope=playoffs')
    assert.equal(gac[0].href, '/tournaments/45')
    assert.equal(gac[0].detail, 'Global Assembly of Champions')
    assert.ok(events.findIndex((row) => row.key === 'playoffs') < events.findIndex((row) => row.key === 'gac'))
  })

  it('opens league standings and the active cup', () => {
    assert.equal(events.find((row) => row.key === 'league').href, '/standings?season=2009')
    assert.equal(events.find((row) => row.key === 'tournament-44').href, '/tournaments/44')
  })
})

describe('activeEventName', () => {
  it('names the cup in progress instead of the phase bucket', () => {
    assert.equal(
      activeEventName({ season: 2009, phase: 'preseason_phase_iii', tournaments }),
      'WorldWide Fight',
    )
  })

  it('names Big XII once while that family is the next event', () => {
    const live = tournaments.map((row) =>
      row.family_key === 'wbl' ? { ...row, status: 'in_progress' } : { ...row, status: 'upcoming' },
    )
    assert.equal(activeEventName({ season: 2009, phase: 'intl_phase_i', tournaments: live }), 'Big XII Tables')
  })

  it('uses League and Offseason for those clocks', () => {
    assert.equal(activeEventName({ season: 2009, phase: 'league', tournaments }), 'League')
    assert.equal(activeEventName({ season: 2009, phase: 'offseason', tournaments }), 'Offseason')
  })

  it('names the playoff or GAC event without merging them', () => {
    assert.equal(activeEventName({ season: 2009, phase: 'postseason_i', tournaments }), 'AL Playoffs')
    assert.equal(
      activeEventName({ season: 2009, phase: 'postseason_ii', tournaments }),
      'Global Assembly of Champions',
    )
    assert.equal(activeEventName({ season: 2009, phase: 'gac', tournaments: tournaments.map((row) => ({ ...row, status: 'complete' })) }), 'GAC')
  })
})

describe('buildSeasonEvents without a ladder', () => {
  it('does not invent a Big XII row when no wbl events exist', () => {
    const plain = tournaments.filter((row) => row.family_key !== 'wbl')
    const events = buildSeasonEvents({ season: 2009, calendarRows, tournaments: plain })
    assert.equal(events.some((row) => row.name === 'Big XII Tables' || String(row.key).startsWith('wbl-')), false)
    const directory = orderDirectoryRows(plain)
    assert.equal(directory.some((row) => row.family_key === 'wbl' || row.family_rollup), false)
  })
})

describe('orderDirectoryRows', () => {
  it('sorts by runtime order and keeps one Big XII row', () => {
    const rows = orderDirectoryRows([
      tournament(44, 'WorldWide Fight', 'preseason_phase_iii', { status: 'in_progress' }),
      ...tournaments.filter((row) => row.family_key === 'wbl'),
      tournament(45, 'Global Assembly of Champions', 'postseason_ii', { type: 'gac', status: 'upcoming' }),
      tournament(43, 'AL Playoffs', 'postseason_i', { type: 'postseason_i', status: 'in_progress' }),
    ])
    assert.deepEqual(
      rows.map((row) => row.name),
      ['Big XII Tables', 'WorldWide Fight', 'AL Playoffs', 'Global Assembly of Champions'],
    )
    assert.equal(rows.filter((row) => row.family_key === 'wbl' || row.family_rollup).length, 1)
  })
})

describe('formatSeasonHeader', () => {
  it('uses the active event name in the season line', () => {
    const line = formatSeasonHeader(
      { season: 2009, current_phase: 'preseason_phase_iii', global_day: 9 },
      'WorldWide Fight',
    )
    assert.match(line, /Day 9, 2009/)
    assert.match(line, /WorldWide Fight/)
    assert.equal(line.includes('Global Day'), false)
    assert.equal(line.includes('Phase Day'), false)
    assert.equal(line.includes('Preseason Phase III'), false)
    assert.equal(line.includes('International Phase'), false)
  })
})
