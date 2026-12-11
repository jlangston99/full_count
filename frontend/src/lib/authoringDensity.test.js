/*
 * FILE GUIDE — authoringDensity.test.js
 * What this is: Unit tests for authoring section open/closed rules (SIM-328).
 * What the user sees: N/A
 * API endpoints: None
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { initialSectionExpanded } from './authoringDensity.js'

describe('initialSectionExpanded', () => {
  it('follows the global collapse preference for ordinary sections', () => {
    assert.equal(initialSectionExpanded({ sectionsCollapsed: true }), false)
    assert.equal(initialSectionExpanded({ sectionsCollapsed: false }), true)
  })

  it('keeps an explicit open or closed choice when expand-all is followed', () => {
    assert.equal(
      initialSectionExpanded({ defaultExpanded: false, sectionsCollapsed: false }),
      false,
    )
    assert.equal(
      initialSectionExpanded({ defaultExpanded: true, sectionsCollapsed: true }),
      true,
    )
  })

  it('starts CSV, berths, rule pack, and standings bar closed even when sections are expanded', () => {
    assert.equal(
      initialSectionExpanded({
        followExpandAll: false,
        defaultExpanded: false,
        sectionsCollapsed: false,
      }),
      false,
    )
    assert.equal(
      initialSectionExpanded({
        followExpandAll: false,
        sectionsCollapsed: false,
      }),
      false,
    )
  })
})
