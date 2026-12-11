import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { buildNationCreatePayload, formFromNationClone, validateNationCreateForm } from './nationCreate.js'

describe('nation create form', () => {
  it('prefills create fields from a cloned nation', () => {
    assert.deepEqual(formFromNationClone({ name: 'Japan', abbreviation: 'JPN', baseball_quality: 5 }), {
      name: 'Japan',
      abbreviation: 'JPN',
      baseball_quality: '5',
    })
  })

  it('sends name, abbreviation, and baseball quality', () => {
    assert.deepEqual(
      buildNationCreatePayload({ name: '  Customia ', abbreviation: ' cus ', baseball_quality: '2' }),
      { name: 'Customia', abbreviation: 'cus', baseball_quality: 2 },
    )
  })

  it('omits a blank abbreviation so a geography match can fill it', () => {
    assert.deepEqual(buildNationCreatePayload({ name: 'Japan', abbreviation: ' ', baseball_quality: '1' }), {
      name: 'Japan',
      baseball_quality: 1,
    })
  })

  it('requires an abbreviation only when no geography profile matched', () => {
    const form = { name: 'Customia', abbreviation: '', baseball_quality: '0' }
    assert.equal(validateNationCreateForm(form, { profileMatched: false }), 'Abbreviation is required unless the name matches a geography profile.')
    assert.equal(validateNationCreateForm(form, { profileMatched: true }), null)
  })
})
