import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  BIG_XII_FAMILY_LOGO_ABBR,
  buildContextSwitcherEvents,
  contextSwitcherSelectValue,
  familyContextEntity,
  hasResolvableLogo,
} from './contextSwitcherEvents.js'

describe('buildContextSwitcherEvents (SIM-447)', () => {
  it('orders by calendar, lists each league, and splits playoffs', () => {
    const calendarRows = [
      { id: 1, kind: 'offseason', schedule_index: 0, name: 'Offseason' },
      {
        id: 2,
        kind: 'family',
        schedule_index: 1,
        name: 'Big XII Tables',
        href: '/tournaments/family/bigxii?season=2009',
        abbreviation: 'BXII',
        logo_path: 'logos/tournaments/Big_XII_Tables_BXII_FF4438_000000.png',
      },
      { id: 3, kind: 'tournament', schedule_index: 2, name: 'World Cup', tournament_id: 10 },
      { id: 4, kind: 'league', schedule_index: 3, name: 'League', href: '/standings?season=2009' },
      { id: 5, kind: 'playoffs', schedule_index: 4, name: 'Playoffs', href: '/tournaments?scope=playoffs' },
      { id: 6, kind: 'gac', schedule_index: 5, name: 'GAC' },
    ]
    const tournaments = [
      { id: 10, name: 'World Cup', season: 2009, type: 'international', runtime_order: [2009, 2] },
      { id: 20, name: 'AL Playoffs', season: 2009, type: 'postseason_i', runtime_order: [2009, 10] },
      { id: 21, name: 'NL Playoffs', season: 2009, type: 'postseason_i', runtime_order: [2009, 11] },
      { id: 30, name: 'Global Assembly of Champions', season: 2009, type: 'gac', runtime_order: [2009, 20] },
    ]
    const leagues = [
      { id: 1, name: 'Pacific Baseball League' },
      { id: 2, name: 'European Super League' },
    ]
    const options = buildContextSwitcherEvents({
      season: 2009,
      calendarRows,
      tournaments,
      leagues,
    })
    assert.deepEqual(
      options.map((row) => row.label),
      [
        'Big XII Tables',
        'World Cup',
        'European Super League',
        'Pacific Baseball League',
        'AL Playoffs',
        'NL Playoffs',
        'Global Assembly of Champions',
      ],
    )
    assert.equal(options.filter((row) => row.kind === 'league').length, 2)
    assert.ok(options.some((row) => row.value === '/leagues/1'))
    assert.ok(options.some((row) => row.value === '/tournaments/20'))
    const familyOption = options.find((row) => row.kind === 'family')
    assert.ok(familyOption?.entity?.logo_path)
    assert.equal(familyOption.entity.abbreviation, BIG_XII_FAMILY_LOGO_ABBR)
  })
})

describe('next-season tournament context (SIM-489)', () => {
  const asianCup = {
    id: 7,
    name: 'Asia Cup',
    abbreviation: 'ASIA',
    season: 2001,
    logo_path: '/static/logos/tournaments/asia_cup_ASIA_112233_445566.png',
  }
  const americanCup = {
    id: 9,
    name: 'American Cup',
    abbreviation: 'AMRC',
    season: 2002,
    logo_path: '/static/logos/tournaments/american_cup_AMRC_d4003a_001e45.png',
    logo_paths: {
      main: '/static/logos/tournaments/american_cup_AMRC_d4003a_001e45.png',
    },
  }
  const calendarRows = [
    { id: 1, kind: 'tournament', schedule_index: 0, name: 'Asia Cup', tournament_id: 7 },
  ]

  it('appends the active next-season tournament instead of falling back to options[0]', () => {
    const options = buildContextSwitcherEvents({
      season: 2001,
      calendarRows,
      tournaments: [asianCup, americanCup],
      leagues: [],
      currentTournament: americanCup,
      currentHref: '/tournaments/9',
      currentLabel: 'American Cup',
    })

    assert.deepEqual(
      options.map((row) => row.value),
      ['/tournaments/7', '/tournaments/9'],
    )
    const current = options.find((row) => row.value === '/tournaments/9')
    assert.equal(current.label, 'American Cup')
    assert.equal(current.offSeason, true)
    assert.equal(current.entity, americanCup)
    assert.equal(
      contextSwitcherSelectValue({ currentValue: '/tournaments/9', options }),
      '/tournaments/9',
    )
    assert.notEqual(
      contextSwitcherSelectValue({ currentValue: '/tournaments/9', options }),
      options[0].value,
    )
  })

  it('keeps the active tournament when its detail row is absent from the list', () => {
    const options = buildContextSwitcherEvents({
      season: 2001,
      calendarRows,
      tournaments: [asianCup],
      currentHref: '/tournaments/9',
      currentLabel: 'American Cup',
    })

    const current = options.find((row) => row.value === '/tournaments/9')
    assert.equal(current.label, 'American Cup')
    assert.equal(current.tournamentId, '9')
  })

  it('pins numeric tournament routes but not family routes', () => {
    const options = [{ value: '/tournaments/7', label: 'Asia Cup' }]
    assert.equal(
      contextSwitcherSelectValue({ currentValue: '/tournaments/9', options }),
      '/tournaments/9',
    )
    assert.equal(
      contextSwitcherSelectValue({ currentValue: '/tournaments/family/bigxii', options }),
      '/tournaments/7',
    )
  })

  it('recognizes a resolved event logo for the brand badge', () => {
    assert.equal(hasResolvableLogo(americanCup), true)
    assert.equal(hasResolvableLogo({ name: 'American Cup', abbreviation: 'AMRC' }), false)
  })
})

describe('familyContextEntity (SIM-457)', () => {
  it('prefers calendar family logo_path and falls back to tournament mark', () => {
    const fromCalendar = familyContextEntity({
      calendarRows: [
        {
          kind: 'family',
          name: 'Big XII Tables',
          abbreviation: 'BXII',
          logo_path: 'logos/tournaments/Big_XII_Tables_BXII_FF4438_000000.png',
        },
      ],
    })
    assert.equal(fromCalendar.abbreviation, 'BXII')
    assert.ok(fromCalendar.logo_path.includes('Big_XII_Tables_BXII'))

    const fromTournament = familyContextEntity({
      calendarRows: [{ kind: 'family', name: 'Big XII Tables' }],
      tournaments: [
        {
          family_key: 'wbl',
          name: 'Big XII Tables I',
          logo_path: 'logos/tournaments/Big_XII_Tables_BXII_FF4438_000000.png',
          color_primary: '#FF4438',
          color_secondary: '#000000',
        },
      ],
    })
    assert.equal(fromTournament.abbreviation, 'BXII')
    assert.ok(fromTournament.logo_path.includes('Big_XII_Tables_BXII'))
  })
})
