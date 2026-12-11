/*
 * FILE GUIDE — regionListSort.test.js
 * What this is: Unit tests for Regions page A–Z / size sorting (SIM-152).
 * What the user sees: N/A — CLI tests.
 * API endpoints: None.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { REGION_LIST_SORT_AZ, REGION_LIST_SORT_SIZE, sortRegionsList } from './regionListSort.js'

describe('sortRegionsList', () => {
  const rows = [
    { name: 'Pacific', nation_names: ['Japan', 'Australia'] },
    { name: 'Europe', nation_names: ['France'] },
    { name: 'Africa', nation_names: ['Kenya', 'Nigeria', 'Ghana'] },
  ]

  it('sorts A–Z by region name', () => {
    assert.deepEqual(
      sortRegionsList(rows, REGION_LIST_SORT_AZ).map((row) => row.name),
      ['Africa', 'Europe', 'Pacific'],
    )
  })

  it('sorts by nation-count descending, then name', () => {
    assert.deepEqual(
      sortRegionsList(rows, REGION_LIST_SORT_SIZE).map((row) => row.name),
      ['Africa', 'Pacific', 'Europe'],
    )
  })
})
