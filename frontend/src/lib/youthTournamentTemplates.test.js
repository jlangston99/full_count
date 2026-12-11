/*
 * FILE GUIDE — youthTournamentTemplates.test.js
 * What this is: Guards the youth template list against a U15 option.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  YOUTH_AGE_BANDS,
  YOUTH_TOURNAMENT_TEMPLATES,
  applyYouthTemplate,
} from './youthTournamentTemplates.js'

describe('youth tournament templates', () => {
  it('offers U18 and U21 only', () => {
    const values = [
      ...YOUTH_AGE_BANDS.map((option) => option.value),
      ...YOUTH_TOURNAMENT_TEMPLATES.map((template) => template.age_band),
      ...YOUTH_TOURNAMENT_TEMPLATES.map((template) => template.id),
    ]
    assert.deepEqual(values.filter((value) => value && value !== ''), ['u18', 'u21', 'u18', 'u21', 'u18', 'u21'])
    assert.equal(values.some((value) => String(value).toLowerCase().includes('u15')), false)
  })

  it('fills a national U18 event and can clear the band', () => {
    const next = applyYouthTemplate({ name: '', phase: '', type: 'league_cup', team_source: 'club' }, YOUTH_TOURNAMENT_TEMPLATES[0])
    assert.equal(next.age_band, 'u18')
    assert.equal(next.team_source, 'national')
    assert.equal(next.type, 'international')
    assert.equal(next.name, 'WorldWide Fight')
    assert.equal(next.abbreviation, 'WWF')
    const cleared = applyYouthTemplate(next, null)
    assert.equal(cleared.age_band, '')
    assert.equal(cleared.name, 'WorldWide Fight')
  })
})
