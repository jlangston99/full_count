import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { readFileSync } from 'node:fs'

import {
  applyPlayerDirectoryFilters,
  directoryPool,
  filtersFromSearch,
  nameMatchesQuery,
  playerListPath,
  playerListShowsFullPageLoading,
  searchFromFilters,
} from './playerDirectory.js'

const rows = [
  { id: 1, name: 'Shohei Ohtani', player_status: 'pro', nation_id: 4, secondary_nation_id: 9, position: 'DH', age: 28, is_active: true, team_id: 12, birth_city: 'Oshu', city: 'Los Angeles', country: 'USA' },
  { id: 2, name: 'Kid Amateur', player_status: 'amateur', nation_id: 4, position: 'CF', age: 16, is_active: true, team_id: null },
  { id: 3, name: 'Free Agent', player_status: 'free_agent', nation_id: 9, position: 'SP', age: 30, is_active: true, team_id: null },
  { id: 4, name: 'Old Retired', player_status: 'retired', nation_id: 4, position: '1B', age: 41, is_active: false, retired_season: 2000, team_id: null },
  { id: 5, name: 'Rostered Ghost', player_status: 'retired', nation_id: 9, secondary_nation_id: 4, position: 'C', age: 40, is_active: false, retired_season: 2001, team_id: 8 },
]

describe('name search', () => {
  it('matches first name, last name, or full name', () => {
    assert.equal(nameMatchesQuery('Shohei Ohtani', 'shohei'), true)
    assert.equal(nameMatchesQuery('Shohei Ohtani', 'OHTANI'), true)
    assert.equal(nameMatchesQuery('Shohei Ohtani', 'shohei ohtani'), true)
    assert.equal(nameMatchesQuery('Shohei Ohtani', 'trout'), false)
  })
})

describe('playerListPath', () => {
  it('uses the directory endpoint and persists search filters', () => {
    const path = playerListPath({
      all: false,
      roster: true,
      retired: false,
      q: 'Ohtani',
      location: 'Tokyo',
      nationId: '4',
      nationIdB: '9',
      position: 'DH',
      minAge: '20',
      maxAge: '35',
      hof: '',
      retiredNumber: '',
      page: 2,
    })
    assert.match(path, /\/api\/players\/directory\?/)
    assert.match(path, /q=Ohtani/)
    assert.match(path, /location=Tokyo/)
    assert.match(path, /nation_id=4/)
    assert.match(path, /nation_id_b=9/)
    assert.match(path, /offset=250/)
  })
})

describe('playerListShowsFullPageLoading', () => {
  it('keeps the search field mounted when a later query path is loading', () => {
    assert.equal(
      playerListShowsFullPageLoading({ loading: true, hasData: false, hasLoadedOnce: false }),
      true,
    )
    assert.equal(
      playerListShowsFullPageLoading({ loading: true, hasData: false, hasLoadedOnce: true }),
      false,
    )
    assert.equal(
      playerListShowsFullPageLoading({ loading: true, hasData: true, hasLoadedOnce: true }),
      false,
    )
  })

  it('Player List uses the loading gate instead of unmounting on every path change', () => {
    const source = readFileSync(new URL('../pages/Players.jsx', import.meta.url), 'utf8')
    assert.match(source, /playerListShowsFullPageLoading/)
    assert.doesNotMatch(source, /\(players\.loading \|\| nations\.loading\) && !players\.data/)
    assert.match(source, /aria-label="Search players"/)
    assert.match(source, /aria-label="Location search"/)
    assert.match(source, /setSearchDraft\(event\.target\.value\)/)
    assert.match(source, /setLocationDraft\(event\.target\.value\)/)
    assert.match(source, /players\.data \?\? lastDirectory/)
  })
})

describe('filtersFromSearch', () => {
  it('defaults to on club roster and keeps q in the URL', () => {
    const filters = filtersFromSearch(new URLSearchParams('q=Ohtani'))
    assert.equal(filters.roster, true)
    assert.equal(filters.retired, false)
    assert.equal(filters.q, 'Ohtani')
    const params = searchFromFilters({ ...filters, all: true, q: 'Ohtani' })
    assert.equal(params.get('all'), '1')
    assert.equal(params.get('q'), 'Ohtani')
  })
})

describe('directoryPool', () => {
  it('maps the roster and retired toggles, including both off as free agents', () => {
    assert.equal(directoryPool({ all: false, roster: true, retired: false }), 'roster')
    assert.equal(directoryPool({ all: false, roster: false, retired: true }), 'retired')
    assert.equal(directoryPool({ all: false, roster: false, retired: false }), 'free_agent')
    assert.equal(directoryPool({ all: false, roster: true, retired: true }), 'union')
    assert.equal(directoryPool({ all: true, roster: false, retired: false }), 'all')
  })
})

describe('applyPlayerDirectoryFilters', () => {
  it('filters status, nation, position, age, Hall of Fame, and retired number', () => {
    const honors = { hofIds: new Set([4]), retiredIds: new Set([4]) }
    const base = {
      all: false,
      roster: true,
      retired: false,
      q: '',
      location: '',
      nationId: '',
      nationIdB: '',
      position: '',
      minAge: '',
      maxAge: '',
      hof: '',
      retiredNumber: '',
    }
    const pros = applyPlayerDirectoryFilters(rows, {
      ...base, nationId: '4', position: 'DH', minAge: '20', maxAge: '35',
    }, honors)
    assert.deepEqual(pros.map((row) => row.id), [1])

    const dual = applyPlayerDirectoryFilters(rows, {
      ...base, all: true, nationId: '9',
    }, honors)
    assert.deepEqual(dual.map((row) => row.id).sort(), [1, 3, 5])

    const bothNations = applyPlayerDirectoryFilters(rows, {
      ...base, all: true, nationId: '4', nationIdB: '9',
    }, honors)
    assert.deepEqual(bothNations.map((row) => row.id).sort(), [1, 5])

    const freeAgents = applyPlayerDirectoryFilters(rows, {
      ...base, roster: false, retired: false,
    }, honors)
    assert.deepEqual(freeAgents.map((row) => row.id), [3])

    const union = applyPlayerDirectoryFilters(rows, {
      ...base, roster: true, retired: true,
    }, honors)
    assert.deepEqual(union.map((row) => row.id).sort(), [1, 4, 5])

    const everyone = applyPlayerDirectoryFilters(rows, {
      ...base, all: true, roster: false, retired: false,
    }, honors)
    assert.deepEqual(everyone.map((row) => row.id).sort(), [1, 2, 3, 4, 5])

    const honored = applyPlayerDirectoryFilters(rows, {
      ...base, roster: false, retired: true, hof: 'yes', retiredNumber: 'yes',
    }, honors)
    assert.deepEqual(honored.map((row) => row.id), [4])
  })
})
