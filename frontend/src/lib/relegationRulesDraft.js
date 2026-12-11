/*
 * FILE GUIDE — relegationRulesDraft.js
 * What this is: Pure draft builders for promotion/relegation rule editors.
 * What the user sees: (none directly — Create/Edit League forms consume these).
 * API endpoints: None
 */
import { normalizeTiebreakerList } from './tiebreakerCriteria.js'

/** Next Id. */
function nextId(prefix) {
  return `${prefix}-${Math.random().toString(36).slice(2, 10)}`
}

/** Empty relegation rule draft for the form. */
export function createEmptyRelegationRule(overrides = {}) {
  return {
    id: nextId('relegation'),
    rule_type: 'bottom_n',
    spots: '2',
    league_scope: true,
    from_subleague: '',
    from_division: '',
    to_league_id: '',
    to_league_name: '',
    to_subleague: 'Main',
    to_division: 'Main',
    to_division_id: '',
    include_wildcard: false,
    wildcard_spots: '1',
    create_tournament: false,
    tournament_id: '',
    series_length: '5',
    tournament_name: '',
    tiebreakers: null,
    // First season the rule may move clubs / color zones (blank = always).
    start_season: '',
    // When authoring top_n, optionally also create bottom_n on the target league.
    create_reciprocal: false,
    ...overrides,
  }
}

/** Map API relegation rule rows into editor drafts (collapses wildcard companions). */
export function relegationRulesFromApi(rules = [], leagues = []) {
  const leagueNameById = Object.fromEntries((leagues || []).map((league) => [league.id, league.name]))
  const drafts = []
  const consumed = new Set()

  for (const rule of rules) {
    if (consumed.has(rule.id) || rule.rule_type === 'wildcard') {
      continue
    }
    const companion = rules.find(
      (other) =>
        other.rule_type === 'wildcard' &&
        !consumed.has(other.id) &&
        other.from_league_id === rule.from_league_id &&
        other.from_division_id === rule.from_division_id &&
        other.to_league_id === rule.to_league_id,
    )
    if (companion) {
      consumed.add(companion.id)
    }
    drafts.push(
      createEmptyRelegationRule({
        id: `existing-${rule.id}`,
        rule_type: rule.rule_type || 'bottom_n',
        spots: String(rule.spots ?? 1),
        league_scope: rule.scope === 'league' || !rule.from_division_id,
        from_subleague: '',
        from_division: rule.from_division_name || '',
        to_league_id: rule.to_league_id ? String(rule.to_league_id) : '',
        to_league_name: rule.to_league_name || leagueNameById[rule.to_league_id] || '',
        to_subleague: rule.to_subleague_name || 'Main',
        to_division: rule.to_division_name || 'Main',
        to_division_id: rule.to_division_id ? String(rule.to_division_id) : '',
        include_wildcard: Boolean(companion),
        wildcard_spots: String(companion?.spots ?? 1),
        create_tournament: false,
        tournament_id: rule.tournament_id ? String(rule.tournament_id) : '',
        series_length: '5',
        tournament_name: rule.tournament_name || '',
        tiebreakers: normalizeTiebreakerList(rule.tiebreakers),
        start_season: rule.start_season != null ? String(rule.start_season) : '',
      }),
    )
  }
  return drafts
}