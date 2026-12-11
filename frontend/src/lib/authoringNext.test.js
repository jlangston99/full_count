/*
 * FILE GUIDE — authoringNext.test.js
 * What this is: Unit tests for post-create next-step targets.
 * What the user sees: N/A.
 * API endpoints: None.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  leagueNextActions,
  showsAuthoringNext,
  teamNextActions,
  tournamentNextActions,
} from './authoringNext.js'

describe('showsAuthoringNext', () => {
  it('matches only the kind passed on the create navigation', () => {
    assert.equal(showsAuthoringNext({ authoringNext: 'league' }, 'league'), true)
    assert.equal(showsAuthoringNext({ authoringNext: 'team' }, 'league'), false)
    assert.equal(showsAuthoringNext(null, 'tournament'), false)
    assert.equal(showsAuthoringNext({}, 'team'), false)
  })
})

describe('leagueNextActions', () => {
  it('offers teams, schedule, standings, and another league', () => {
    const actions = leagueNextActions(12)
    assert.deepEqual(
      actions.map((action) => action.label),
      ['Edit teams', 'Edit schedule', 'Open standings', 'Create another'],
    )
    assert.equal(actions[0].to, '/teams/new?league_id=12')
    assert.equal(actions[1].to, '/leagues/12/edit#league-schedule')
    assert.equal(actions[2].scrollTo, 'league-standings')
    assert.equal(actions[3].to, '/create-league')
  })
})

describe('teamNextActions', () => {
  it('opens the team editor for park and colors', () => {
    assert.deepEqual(teamNextActions(7), [
      { id: 'park', label: 'Edit park & colors', to: '/teams/7/edit' },
    ])
  })
})

describe('tournamentNextActions', () => {
  it('offers stages, berths, and another tournament', () => {
    const actions = tournamentNextActions(4)
    assert.equal(actions[0].to, '/tournaments/4/edit')
    assert.equal(actions[1].to, '/tournaments/4#berths')
    assert.equal(actions[2].to, '/create-tournament')
  })
})
