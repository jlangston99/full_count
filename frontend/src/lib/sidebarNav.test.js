import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  bigXiiNavVisible,
  navItemIsActive,
  sidebarGroups,
} from './sidebarNav.js'

const TITLES = ['HOME', 'CLUB', 'INTERNATIONAL', 'PLAYERS', 'HISTORY', 'SETTINGS']

describe('sidebarGroups', () => {
  it('uses the locked groups with Calendar under HOME', () => {
    const groups = sidebarGroups({ tournaments: [{ family_key: 'wbl' }], tournamentsLoaded: true })
    assert.deepEqual(groups.map((group) => group.title), TITLES)
    const home = groups.find((group) => group.title === 'HOME')
    assert.deepEqual(home.items.map((item) => item.label), ['Home', 'Calendar', 'Schedule', 'News'])
    assert.equal(home.items[1].to, '/calendar')
    assert.equal(home.items[2].to, '/schedule')
    const labels = groups.flatMap((group) => group.items.map((item) => item.label))
    assert.equal(labels.includes('Amateurs'), false)
    assert.equal(labels.includes('Free agents'), false)
    assert.equal(labels.includes('Franchise Map'), false)
    assert.equal(labels.includes('Power Rankings'), true)
    assert.equal(labels.includes('Power Rankings (Club Rankings)'), false)
    assert.equal(labels.includes('Big XII Tables'), true)
    assert.equal(labels.includes('Player List'), true)
    assert.equal(labels.includes('Transaction Log'), true)
    assert.equal(labels.includes('Latest Result'), true)
    const settings = groups.find((group) => group.title === 'SETTINGS')
    assert.equal(settings.items[0].label, 'Edit League')
    const regions = settings.items.find((item) => item.to === '/create-regions')
    assert.equal(regions.label, 'Edit Regions')
    assert.equal(
      settings.items.some((item) => item.to === '/confirm-region-locations'),
      false,
    )
    assert.equal(labels.includes('Confirm Locations'), false)
    const logos = settings.items.find((item) => item.to === '/logo-management')
    assert.equal(logos.label, 'Logo Management')
  })

  it('omits Big XII when the ladder has never started', () => {
    const groups = sidebarGroups({ tournaments: [{ family_key: 'wbc', type: 'international' }], tournamentsLoaded: true })
    const international = groups.find((group) => group.title === 'INTERNATIONAL')
    assert.deepEqual(international.items.map((item) => item.label), ['Tournaments', 'Rankings'])
  })

  it('keeps Big XII when a later flag is off but events already exist', () => {
    assert.equal(
      bigXiiNavVisible({
        tournaments: [{ type: 'wbl' }],
        tournamentsLoaded: true,
        worldActive: { wbl_enabled: false },
      }),
      true,
    )
  })

  it('hides Big XII when the world flag says it has never started', () => {
    assert.equal(
      bigXiiNavVisible({
        tournaments: [],
        tournamentsLoaded: true,
        worldActive: { wbl_enabled: false },
      }),
      false,
    )
  })

  it('follows wbl_started when the tournament list has not caught up', () => {
    assert.equal(
      bigXiiNavVisible({
        tournaments: [],
        tournamentsLoaded: true,
        worldActive: { wbl_enabled: false, wbl_started: true },
      }),
      true,
    )
    assert.equal(
      bigXiiNavVisible({
        tournaments: [],
        tournamentsLoaded: false,
        worldActive: { wbl_enabled: true, wbl_started: false },
      }),
      false,
    )
  })
})

describe('navItemIsActive', () => {
  it('matches tournament scope and franchise-map mode separately', () => {
    assert.equal(
      navItemIsActive('/tournaments?scope=playoffs', { pathname: '/tournaments', search: '?scope=playoffs' }),
      true,
    )
    assert.equal(
      navItemIsActive('/tournaments?scope=club', { pathname: '/tournaments', search: '?scope=playoffs' }),
      false,
    )
    assert.equal(
      navItemIsActive('/franchise-map?mode=realignment', { pathname: '/franchise-map', search: '?mode=realignment' }),
      true,
    )
    assert.equal(
      navItemIsActive('/franchise-map?mode=expansion', { pathname: '/franchise-map', search: '?mode=relocation' }),
      false,
    )
    assert.equal(navItemIsActive('/', { pathname: '/news', search: '' }), false)
    assert.equal(navItemIsActive('/players', { pathname: '/players/amateurs', search: '' }), true)
  })
})
