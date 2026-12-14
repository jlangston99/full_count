/*
 * FILE GUIDE — qualifyingTiebreakers.test.js
 * What this is: Unit tests for qualifying tiebreaker stage titles and waiting notes (SIM-568).
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { qualifyingStageTitle, qualifyingTiebreakerNotes } from './qualifyingTiebreakers.js'

const gac = { type: 'gac', abbreviation: 'GAC' }

describe('qualifyingStageTitle', () => {
  it('keeps the single Stage 0 title when there is one tiebreaker stage', () => {
    const stage = { stage_number: 0, name: 'GAC Qualifying Tiebreaker', config: { qualifying_tiebreaker: true } }
    assert.equal(qualifyingStageTitle(stage, gac), 'Stage 0: GAC Qualifying Tiebreaker')
  })

  it('labels overlapping tiebreaker waves in calendar order', () => {
    const first = {
      stage_number: -1,
      name: 'GAC Qualifying Tiebreaker',
      config: { tiebreaker_wave: 1, tiebreaker_wave_count: 2 },
    }
    const second = { stage_number: 0, name: 'GAC Qualifying Tiebreaker', config: { tiebreaker_wave: 2, tiebreaker_wave_count: 2 } }
    assert.equal(qualifyingStageTitle(first, gac), 'Stage 0: GAC Qualifying Tiebreaker (1 of 2)')
    assert.equal(qualifyingStageTitle(second, gac), 'Stage 0: GAC Qualifying Tiebreaker (2 of 2)')
  })

  it('leaves authored stages alone', () => {
    assert.equal(qualifyingStageTitle({ stage_number: 1, name: 'Group Stage' }, gac), 'Stage 1: Group Stage')
  })
})

describe('qualifyingTiebreakerNotes', () => {
  it('shows a later tie as waiting on the earlier tie', () => {
    const notes = qualifyingTiebreakerNotes({
      config: {
        waiting_groups: [
          {
            name: 'WorldWide Fight',
            spots: 2,
            waiting_on: ['Asian Club Cup'],
            candidate_team_names: ['Toronto', 'Santiago', 'Majuro'],
          },
        ],
      },
    })
    assert.equal(notes.length, 1)
    assert.equal(notes[0].status, 'waiting')
    assert.match(notes[0].text, /Waiting on the Asian Club Cup tiebreaker/)
    assert.match(notes[0].text, /Toronto, Santiago and Majuro play for 2 spots/)
  })

  it('explains a tie that was not needed', () => {
    const notes = qualifyingTiebreakerNotes({
      config: { skipped_groups: [{ name: 'WorldWide Fight', qualified_team_names: ['Auckland'], backfilled_team_names: [] }] },
    })
    assert.equal(notes[0].status, 'not needed')
    assert.match(notes[0].text, /Auckland qualified directly/)
  })

  it('returns nothing for ordinary stages', () => {
    assert.deepEqual(qualifyingTiebreakerNotes({ config: {} }), [])
    assert.deepEqual(qualifyingTiebreakerNotes(null), [])
  })
})
