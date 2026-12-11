/*
 * FILE GUIDE — offseasonChecklist.test.js
 * What this is: Sign-off list before Confirm offseason.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  OFFSEASON_CHECKLIST_ITEMS,
  offseasonChecklistComplete,
} from './offseasonChecklist.js'

describe('offseasonChecklistComplete', () => {
  it('requires every listed item', () => {
    assert.equal(offseasonChecklistComplete([]), false)
    assert.equal(offseasonChecklistComplete(OFFSEASON_CHECKLIST_ITEMS.slice(0, 3).map((item) => item.id)), false)
    assert.equal(
      offseasonChecklistComplete(OFFSEASON_CHECKLIST_ITEMS.map((item) => item.id)),
      true,
    )
  })

  it('includes assign-divisions for promo/rel clubs', () => {
    assert.ok(OFFSEASON_CHECKLIST_ITEMS.some((item) => item.id === 'assign-divisions'))
  })
})
