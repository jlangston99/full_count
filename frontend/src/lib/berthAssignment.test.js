/*
 * FILE GUIDE — berthAssignment.test.js
 * What this is: Unit tests for GAC/club vs national-team berth pickers.
 * What the user sees: N/A — CLI tests for the assign-team dropdown.
 * API endpoints: Asserts filtering of /api/teams/picker rows on the berths UI.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { teamsForBerthAssignment } from './berthAssignment.js'

const pool = [
  { id: 1, name: 'Caracas', nick_name: 'Lions', abbreviation: 'CAR', league_id: 3, is_national: false },
  { id: 2, name: 'Moscow', nick_name: 'Bears', abbreviation: 'MOS', league_id: 2, is_national: false },
  { id: 3, name: 'Boston', nick_name: 'Union', abbreviation: 'BOS', league_id: 1, is_national: false },
  { id: 10, name: 'Venezuela', country: 'Venezuela', abbreviation: 'VEN', league_id: null, is_national: true },
  { id: 11, name: 'Russia', country: 'Russia', abbreviation: 'RUS', league_id: null, is_national: true },
]

describe('GAC berth assign picker', () => {
  it('shows only that league’s clubs for a league-table GAC berth', () => {
    const choices = teamsForBerthAssignment(
      { target_team_source: 'club', target_tournament_type: 'gac', source_league_id: 2 },
      pool,
    )
    assert.deepEqual(choices.map((team) => team.id), [2])
  })

  it('hides national teams on a club GAC even without a source league', () => {
    const choices = teamsForBerthAssignment(
      { target_team_source: 'club', target_tournament_type: 'gac' },
      pool,
    )
    assert.deepEqual(choices.map((team) => team.id), [1, 2, 3])
  })

  it('uses the GAC club fallback when the row omits team_source', () => {
    const choices = teamsForBerthAssignment(
      { target_tournament_type: 'gac', source_league_id: 3 },
      pool,
      'club',
    )
    assert.deepEqual(choices.map((team) => team.id), [1])
  })

  it('keeps national teams for international berths', () => {
    const choices = teamsForBerthAssignment(
      { target_team_source: 'national', target_tournament_type: 'international' },
      pool,
    )
    assert.deepEqual(choices.map((team) => team.id), [10, 11])
  })
})
