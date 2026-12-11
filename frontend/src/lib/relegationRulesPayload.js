/*
 * FILE GUIDE — relegationRulesPayload.js
 * What this is: Pure helpers for promotion/relegation rule API payloads.
 * What the user sees: (none directly — shared by Create/Edit League forms).
 * API endpoints: Shapes relegation_rules on POST/PATCH /api/leagues
 */

/** Build API relegation_rules payload from editor drafts. */
export function buildRelegationRulesPayload(rules, { leagues = [], structure = [] } = {}) {
  const leagueById = Object.fromEntries((leagues || []).map((league) => [String(league.id), league]))
  const firstSub = structure[0]
  const firstDiv = firstSub?.divisions?.[0]

  return (rules || [])
    .filter((rule) => rule.to_league_id || rule.to_league_name)
    .map((rule) => {
      const target = leagueById[String(rule.to_league_id)]
      const payload = {
        rule_type: rule.rule_type || 'bottom_n',
        spots: Number.parseInt(String(rule.spots || '1'), 10) || 1,
        to_league_name: target?.name || rule.to_league_name,
        to_league_id: rule.to_league_id ? Number(rule.to_league_id) : undefined,
        to_subleague: rule.to_subleague || 'Main',
        to_division: rule.to_division || 'Main',
        league_scope: Boolean(rule.league_scope),
        include_wildcard: Boolean(rule.include_wildcard),
        wildcard_spots: Number.parseInt(String(rule.wildcard_spots || '1'), 10) || 1,
      }
      if (rule.to_division_id) {
        const divisionId = Number(rule.to_division_id)
        if (Number.isFinite(divisionId) && divisionId > 0) {
          payload.to_division_id = divisionId
        }
      }
      if (!rule.league_scope) {
        payload.from_subleague = rule.from_subleague || firstSub?.name || ''
        payload.from_division = rule.from_division || firstDiv?.name || ''
      }
      if (rule.rule_type === 'playoff') {
        if (rule.create_tournament) {
          payload.create_tournament = true
          payload.series_length = Number.parseInt(String(rule.series_length || '5'), 10) || 5
          if (rule.tournament_name?.trim()) {
            payload.tournament_name = rule.tournament_name.trim()
          }
        } else if (rule.tournament_id) {
          payload.tournament_id = Number(rule.tournament_id)
        }
      }
      if (Array.isArray(rule.tiebreakers) && rule.tiebreakers.length) {
        payload.tiebreakers = rule.tiebreakers.filter((id) => typeof id === 'string')
      } else if (rule.tiebreakers === null) {
        payload.tiebreakers = null
      }
      if (rule.start_season != null && rule.start_season !== '') {
        const startSeason = Number.parseInt(String(rule.start_season), 10)
        if (Number.isFinite(startSeason)) {
          payload.start_season = startSeason
        }
      }
      if (rule.rule_type === 'top_n' && rule.create_reciprocal) {
        payload.create_reciprocal = true
      }
      return payload
    })
}
