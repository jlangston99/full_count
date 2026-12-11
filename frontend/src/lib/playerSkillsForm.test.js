/*
 * FILE GUIDE — playerSkillsForm.test.js
 * What this is: Unit tests for player skills form validation (SIM-257).
 * What the user sees: N/A — CLI tests for rating ranges before PATCH.
 * API endpoints: Asserts client rules match backend 1…max_pot rejection.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  HITTER_SKILLS,
  PITCHER_SKILLS,
  buildSkillsPayload,
  skillMaxPot,
  skillsFormFromRow,
  validatePlayerSkillsForm,
  validateSkillField,
} from './playerSkillsForm.js'

describe('SIM-257 player skills form', () => {
  it('skillMaxPot clamps to 20–99 with default 80', () => {
    assert.equal(skillMaxPot(undefined), 80)
    assert.equal(skillMaxPot(50), 50)
    assert.equal(skillMaxPot(10), 20)
    assert.equal(skillMaxPot(120), 99)
  })

  it('skillsFormFromRow stringifies ratings and season', () => {
    const form = skillsFormFromRow({ season: 2026, contact: 55, power: null, defense: 40 })
    assert.equal(form.season, '2026')
    assert.equal(form.contact, '55')
    assert.equal(form.power, '')
    assert.equal(form.defense, '40')
  })

  it('rejects out-of-range and non-integer values without silent drop', () => {
    assert.match(validateSkillField('contact', '0', 80), /between 1 and 80/)
    assert.match(validateSkillField('contact', '81', 80), /between 1 and 80/)
    assert.match(validateSkillField('contact', '12.5', 80), /integer/)
    assert.match(validateSkillField('contact', 'abc', 80), /integer/)
    assert.equal(validateSkillField('contact', '55', 80), null)
    assert.equal(validateSkillField('contact', '', 80), null)
    assert.match(validateSkillField('defense', '', 80), /Defense must/)
  })

  it('validatePlayerSkillsForm surfaces field errors for hitters', () => {
    const form = {
      season: '2026',
      contact: '100',
      power: '50',
      eye: '50',
      speed: '50',
      defense: '40',
    }
    const result = validatePlayerSkillsForm(form, HITTER_SKILLS, 80)
    assert.equal(result.ok, false)
    assert.match(result.fieldErrors.contact, /between 1 and 80/)
    assert.match(result.message, /invalid/)
  })

  it('buildSkillsPayload sends null for cleared optional skills', () => {
    const payload = buildSkillsPayload(
      {
        season: '2026',
        stuff: '60',
        control: '',
        velocity: '55',
        stamina: '50',
        defense: '45',
      },
      PITCHER_SKILLS,
    )
    assert.deepEqual(payload, {
      season: 2026,
      stuff: 60,
      control: null,
      velocity: 55,
      stamina: 50,
      defense: 45,
    })
  })
})
