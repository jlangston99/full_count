/*
 * FILE GUIDE — leagueTeamsValidation.js
 * What this is: Pure validation for shared Teams authoring rows.
 * What the user sees: (none directly — TeamsSection.jsx renders the errors).
 * API endpoints: None
 */
import { cleanText, hasStartedTeam } from './leagueAuthoring.js'

/** Started rows missing name, nickname, abbreviation, or country. */
export function spreadsheetRowError(team, defaultCountry = '') {
  if (!hasStartedTeam(team)) return null
  const missing = []
  if (!cleanText(team.name)) missing.push('name')
  if (!cleanText(team.nick_name)) missing.push('nickname')
  if (!cleanText(team.abbreviation)) missing.push('abbreviation')
  if (!cleanText(team.country) && !cleanText(defaultCountry)) missing.push('country')
  if (!missing.length) return null
  return `Needs ${missing.join(', ')}.`
}