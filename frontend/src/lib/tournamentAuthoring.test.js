/*
 * FILE GUIDE — tournamentAuthoring.test.js
 * What this is: Unit tests for SIM-48 this/next edition berth payloads.
 * What the user sees: N/A — CLI tests for Create/Edit downstream berths.
 * API endpoints: Asserts qualifier_spots payload for POST/PATCH /api/tournaments
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  allowsMultiLeagueClubEntrants,
  BERTH_EDITION_NEXT,
  BERTH_EDITION_THIS,
  BERTH_RECIPE_CHAMPION,
  BERTH_RECIPE_LEAGUE_PLAYOFF,
  BERTH_RECIPE_LEAGUE_TABLE,
  PLAYOFF_MODE_DIVISION,
  TARGET_TOURNAMENT_SELF,
  berthTargetLabel,
  buildEntryConfig,
  clubStandingsLeagueIds,
  isAmericasLeagueRegion,
  qualifiersFromApi,
  qualifiersToPayload,
  berthRecipeError,
  BIG_XII_FAMILY_HREF,
  BIG_XII_FAMILY_NAME,
  BIG_XII_TYPE_LABEL,
  collapseWblDirectoryRows,
  familyLadderNeighbors,
  recipesToPayload,
  tournamentAbbreviationLabel,
  tournamentAgeBandLabel,
  tournamentHubScope,
  tournamentSeriesKey,
  tournamentSeriesOptions,
  tournamentTypeLabel,
} from './tournamentAuthoring.js'

describe('SIM-48 this / next edition berth payload', () => {
  it('persists next edition as source season + 1 without a year field', () => {
    const payload = qualifiersToPayload(
      [
        {
          target_series_key: TARGET_TOURNAMENT_SELF,
          edition: BERTH_EDITION_NEXT,
          qualifier_type: 'tournament_winner',
          spots: '1',
          notes: 'Winner returns next year',
        },
      ],
      2026,
    )
    assert.equal(payload.length, 1)
    assert.equal(payload[0].edition, 'next')
    assert.equal(payload[0].target_season, 2027)
    assert.equal(payload[0].target_tournament_id, null)
    assert.equal(payload[0].target_series_key, TARGET_TOURNAMENT_SELF)
    assert.equal('target_year' in payload[0], false)
  })

  it('defaults this edition to the source season', () => {
    const payload = qualifiersToPayload(
      [
        {
          target_series_key: 'abbr:gac',
          edition: BERTH_EDITION_THIS,
          qualifier_type: 'tournament_winner',
          spots: '1',
        },
      ],
      2026,
    )
    assert.equal(payload[0].edition, 'this')
    assert.equal(payload[0].target_season, 2026)
    assert.equal(payload[0].target_series_key, 'abbr:gac')
  })

  it('hydrates next edition from target_season without exposing a year spinner value', () => {
    const rows = qualifiersFromApi(
      [
        {
          id: 9,
          target_season: 2027,
          target_tournament_id: null,
          target_series_key: 'abbr:gac',
          qualifier_type: 'tournament_winner',
          spots: 1,
          notes: '',
        },
      ],
      { sourceSeason: 2026, selfAbbreviation: 'GAC', selfName: 'Global Assembly of Champions' },
    )
    assert.equal(rows[0].edition, BERTH_EDITION_NEXT)
    assert.equal(rows[0].target_series_key, TARGET_TOURNAMENT_SELF)
  })

  it('collapses cadence-gap next-edition siblings into one edit row', () => {
    const rows = qualifiersFromApi(
      [
        {
          id: 11,
          target_season: 2027,
          target_tournament_id: null,
          target_series_key: 'abbr:cupy',
          qualifier_type: 'tournament_winner',
          spots: 1,
          notes: '',
        },
        {
          id: 12,
          target_season: 2028,
          target_tournament_id: null,
          target_series_key: 'abbr:cupy',
          qualifier_type: 'tournament_winner',
          spots: 1,
          notes: '',
        },
      ],
      { sourceSeason: 2026 },
    )
    assert.equal(rows.length, 1)
    assert.equal(rows[0].id, 11)
    assert.equal(rows[0].edition, BERTH_EDITION_NEXT)
    assert.equal(rows[0].target_series_key, 'abbr:cupy')
  })

  it('lists unique series plus this tournament, not per-year rows', () => {
    const options = tournamentSeriesOptions(
      [
        { id: 1, name: 'Global Assembly of Champions', abbreviation: 'GAC', season: 2025 },
        { id: 2, name: 'Global Assembly of Champions', abbreviation: 'GAC', season: 2026 },
        { id: 3, name: 'World Baseball Classic', abbreviation: 'WBC', season: 2026 },
      ],
      { selfName: 'Global Assembly of Champions', selfAbbreviation: 'GAC' },
    )
    const values = options.map((option) => option.value)
    assert.ok(values.includes(TARGET_TOURNAMENT_SELF))
    assert.ok(values.includes('abbr:wbc'))
    assert.equal(values.filter((value) => value === 'abbr:gac').length, 0)
    assert.equal(tournamentSeriesKey({ abbreviation: 'GAC', name: 'Global Assembly of Champions' }), 'abbr:gac')
  })

  it('labels next edition of this tournament without a year number', () => {
    const label = berthTargetLabel(
      { target_series_key: TARGET_TOURNAMENT_SELF, edition: BERTH_EDITION_NEXT },
      [{ value: TARGET_TOURNAMENT_SELF, label: 'This tournament — GAC' }],
    )
    assert.equal(label, 'Next edition of this tournament')
    assert.equal(label.includes('202'), false)
  })
})

describe('SIM-299 berth recipes', () => {
  it('sends recipe rules without a locked club', () => {
    const payload = recipesToPayload([
      {
        kind: BERTH_RECIPE_CHAMPION,
        edition: BERTH_EDITION_THIS,
        target_series_key: 'abbr:wc',
        source_stage_number: '1',
        spots: '1',
      },
      {
        kind: BERTH_RECIPE_LEAGUE_PLAYOFF,
        edition: BERTH_EDITION_NEXT,
        target_series_key: TARGET_TOURNAMENT_SELF,
        playoff_mode: PLAYOFF_MODE_DIVISION,
        wildcard_spots: '3',
        top_n: '6',
      },
    ])
    assert.equal(payload.length, 2)
    assert.equal(payload[0].kind, 'champion')
    assert.equal(payload[0].source_stage_number, 1)
    assert.equal('assigned_team_id' in payload[0], false)
    assert.equal(payload[1].playoff_mode, 'division_wildcards')
    assert.equal(payload[1].wildcard_spots, 3)
    assert.equal(payload[1].edition, 'next')
  })

  it('sends a league table recipe with a source league and no playoff', () => {
    const payload = recipesToPayload([
      {
        kind: BERTH_RECIPE_LEAGUE_TABLE,
        edition: BERTH_EDITION_THIS,
        target_series_key: TARGET_TOURNAMENT_SELF,
        source_league_id: '12',
        spots: '1',
      },
    ])
    assert.equal(payload.length, 1)
    assert.equal(payload[0].kind, 'league_table')
    assert.equal(payload[0].source_league_id, 12)
    assert.equal(payload[0].spots, 1)
    assert.equal('source_stage_number' in payload[0], false)
  })

  it('requires a source league for league table berths', () => {
    assert.equal(
      berthRecipeError({
        kind: BERTH_RECIPE_LEAGUE_TABLE,
        edition: BERTH_EDITION_THIS,
        target_series_key: TARGET_TOURNAMENT_SELF,
        source_league_id: '',
        spots: '1',
      }),
      'League table berths need a source league.',
    )
  })
})

describe('allowsMultiLeagueClubEntrants', () => {
  it('unlocks multi-league for Postseason II and cups', () => {
    assert.equal(allowsMultiLeagueClubEntrants('postseason_ii'), true)
    assert.equal(allowsMultiLeagueClubEntrants('league_cup'), true)
  })

  it('keeps Postseason I, GAC, and international single-league / berth-only', () => {
    assert.equal(allowsMultiLeagueClubEntrants('postseason_i'), false)
    assert.equal(allowsMultiLeagueClubEntrants('postseason'), false)
    assert.equal(allowsMultiLeagueClubEntrants('gac'), false)
    assert.equal(allowsMultiLeagueClubEntrants('international'), false)
    assert.equal(allowsMultiLeagueClubEntrants(''), false)
  })
})

describe('clubStandingsLeagueIds', () => {
  it('uses attached leagues for multi-league types', () => {
    assert.deepEqual(
      clubStandingsLeagueIds({ type: 'league_cup', attachedLeagueIds: ['3', '7'], leagueId: '9' }),
      [3, 7],
    )
  })

  it('uses primary league for Postseason I', () => {
    assert.deepEqual(
      clubStandingsLeagueIds({ type: 'postseason_i', attachedLeagueIds: ['3'], leagueId: '9' }),
      [9],
    )
  })
})

describe('buildEntryConfig seeding (SIM-360)', () => {
  const wildcardRules = [
    { scope: 'division', selection: 'top_n', spots: '1', after: '0' },
    { scope: 'division', selection: 'top_n', spots: '1', after: '0' },
    { scope: 'league', selection: 'wildcard', spots: '2', after: '0' },
  ]

  it('forces winners-first when wildcards use rule_order', () => {
    const config = buildEntryConfig({
      entryRules: wildcardRules,
      seeding: { order: 'rule_order', bracket: 'standard' },
      leagueIds: [1],
    })
    assert.equal(config.seeding.order, 'rule_order')
    assert.equal(config.seeding.wildcards_seeded_last, true)
  })

  it('does not force winners-first under league_standing', () => {
    const config = buildEntryConfig({
      entryRules: wildcardRules,
      seeding: { order: 'league_standing', bracket: 'standard' },
      leagueIds: [1],
    })
    assert.equal(config.seeding.order, 'league_standing')
    assert.equal(config.seeding.wildcards_seeded_last, undefined)
  })
})

describe('isAmericasLeagueRegion', () => {
  it('matches seeded Americas region labels', () => {
    assert.equal(isAmericasLeagueRegion('Anglo America'), true)
    assert.equal(isAmericasLeagueRegion('Central America & Caribbean'), true)
    assert.equal(isAmericasLeagueRegion('South America'), true)
    assert.equal(isAmericasLeagueRegion('Europe'), false)
  })
})

describe('tournamentHubScope', () => {
  it('sends postseason types to playoffs regardless of team_source', () => {
    assert.equal(tournamentHubScope({ type: 'postseason_i', team_source: 'club' }), 'playoffs')
    assert.equal(tournamentHubScope({ type: 'postseason_ii' }), 'playoffs')
    assert.equal(tournamentHubScope({ type: 'postseason' }), 'playoffs')
  })

  it('sends GAC and league cups to club tournaments', () => {
    assert.equal(tournamentHubScope({ type: 'gac', team_source: 'club' }), 'club')
    assert.equal(tournamentHubScope({ type: 'league_cup' }), 'club')
  })

  it('sends national-sourced and international events to national tournaments', () => {
    assert.equal(tournamentHubScope({ type: 'international', team_source: 'national' }), 'national')
  })
})

describe('collapseWblDirectoryRows', () => {
  it('replaces each season of Big XII conferences with one family hub row', () => {
    const rows = [
      { id: 1, name: 'World Baseball Classic', season: 2009, family_key: null, status: 'upcoming' },
      { id: 10, name: 'Big XII Tables I', season: 2009, family_key: 'wbl', family_tier: 1, status: 'complete', total_entrants: 12, champion: { team_id: 7, team_name: 'Japan' } },
      { id: 11, name: 'Big XII Tables II', season: 2009, family_key: 'wbl', family_tier: 2, status: 'in_progress', total_entrants: 12, champion: { team_id: 8, team_name: 'Croatia' } },
      { id: 12, name: 'Big XII Tables III', season: 2009, family_key: 'wbl', status: 'upcoming', total_entrants: 12 },
      { id: 20, name: 'Big XII Tables I', season: 2008, family_key: 'wbl', status: 'complete', total_entrants: 12 },
    ]
    const collapsed = collapseWblDirectoryRows(rows)
    assert.equal(collapsed.length, 3)
    assert.equal(collapsed[0].name, 'World Baseball Classic')
    assert.equal(collapsed[1].name, BIG_XII_FAMILY_NAME)
    assert.equal(collapsed[1].directory_href, BIG_XII_FAMILY_HREF)
    assert.equal(collapsed[1].family_rollup, true)
    assert.equal(collapsed[1].abbreviation, BIG_XII_TYPE_LABEL)
    assert.equal(collapsed[1].status, 'in_progress')
    assert.equal(collapsed[1].champion.team_name, 'Japan')
    assert.equal(collapsed[2].status, 'upcoming')
  })
})

describe('SIM-350 directory labels', () => {
  it('maps wbl type and U18 age/abbr to XII / WWF', () => {
    assert.equal(tournamentTypeLabel({ type: 'wbl', family_key: 'wbl' }), BIG_XII_TYPE_LABEL)
    assert.equal(tournamentTypeLabel({ family_rollup: true, type: 'wbl' }), BIG_XII_TYPE_LABEL)
    assert.equal(tournamentAbbreviationLabel({ family_rollup: true }), BIG_XII_TYPE_LABEL)
    assert.equal(tournamentAbbreviationLabel({ abbreviation: 'WBL-II', family_key: 'wbl' }), 'XII-II')
    assert.equal(tournamentAbbreviationLabel({ abbreviation: 'U18', age_band: 'u18' }), 'WWF')
    assert.equal(tournamentAgeBandLabel('u18'), 'U18')
    assert.equal(tournamentAgeBandLabel('u21'), 'U21')
  })
})

describe('SIM-523 age-band labels', () => {
  it('does not confuse the U18 age band with the WWF tournament abbreviation', () => {
    assert.equal(tournamentAgeBandLabel('u18'), 'U18')
    assert.equal(
      tournamentAbbreviationLabel({ name: 'WorldWide Fight', abbreviation: 'WWF', age_band: 'u18' }),
      'WWF',
    )
  })
})

describe('SIM-527 family ladder neighbors', () => {
  const events = [
    { id: 10, tier: 1, name: 'Big XII Table I', season: 2009 },
    { id: 11, tier: 2, name: 'Big XII Table II', season: 2009 },
    { id: 12, tier: 3, name: 'Big XII Table III', season: 2009 },
    { id: 13, tier: 13, name: 'Big XII Table XIII', season: 2009 },
  ]

  it('resolves one up / one down by family_tier within the same season', () => {
    const mid = familyLadderNeighbors(
      { family_key: 'wbl', family_tier: 2, season: 2009 },
      events,
    )
    assert.equal(mid.up.id, 10)
    assert.equal(mid.down.id, 12)
  })

  it('hides dead ends at tier 1 and tier 13', () => {
    const top = familyLadderNeighbors(
      { family_key: 'wbl', family_tier: 1, season: 2009 },
      events,
    )
    assert.equal(top.up, null)
    assert.equal(top.down.id, 11)

    const bottom = familyLadderNeighbors(
      { family_key: 'wbl', family_tier: 13, season: 2009 },
      events,
    )
    assert.equal(bottom.up, null)
    assert.equal(bottom.down, null)

    const nearBottom = familyLadderNeighbors(
      { family_key: 'wbl', family_tier: 13, season: 2009 },
      [...events, { id: 99, tier: 12, name: 'Big XII Table XII', season: 2009 }],
    )
    assert.equal(nearBottom.up.id, 99)
    assert.equal(nearBottom.down, null)
  })

  it('skips non–Big XII tournaments', () => {
    const none = familyLadderNeighbors(
      { family_key: null, family_tier: 2, season: 2009 },
      events,
    )
    assert.equal(none.up, null)
    assert.equal(none.down, null)
  })
})
